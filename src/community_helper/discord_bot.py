from __future__ import annotations

import asyncio
import logging
from collections import defaultdict, deque
from typing import Any

import discord
from discord.ext import commands, tasks

from .config import Settings
from .database import Database, utc_now
from .models import TransitionResult, ValidationSnapshot, ValidationStatus, VoteChoice
from .service import CommunityHelperService, is_question_message, parse_library_query

LOGGER = logging.getLogger(__name__)
APPROVE_EMOJI = "✅"
REJECT_EMOJI = "❌"


def clipped(value: str, limit: int) -> str:
    value = value.strip()
    return value if len(value) <= limit else f"{value[: limit - 1]}…"


class SubmissionLimiter:
    def __init__(self, limit: int) -> None:
        self.limit = limit
        self._events: dict[tuple[int, int], deque[float]] = defaultdict(deque)

    def allow(self, guild_id: int, user_id: int, now: float) -> bool:
        events = self._events[(guild_id, user_id)]
        while events and now - events[0] >= 60:
            events.popleft()
        if len(events) >= self.limit:
            return False
        events.append(now)
        return True


class CategoryModal(discord.ui.Modal, title="Save approved answer"):
    category = discord.ui.TextInput(
        label="Category", placeholder="Example: Technical", max_length=100
    )
    tags = discord.ui.TextInput(
        label="Tags (optional)",
        placeholder="Comma-separated search terms",
        max_length=500,
        required=False,
    )

    def __init__(self, bot: CommunityHelperBot, validation_message_id: int) -> None:
        super().__init__(custom_id=f"ch:category:modal:{validation_message_id}")
        self.bot = bot
        self.validation_message_id = validation_message_id

    async def on_submit(self, interaction: discord.Interaction) -> None:
        await self.bot.finish_category(
            interaction,
            self.validation_message_id,
            str(self.category),
            str(self.tags),
        )


class CommunityHelperBot(commands.Bot):
    def __init__(self, settings: Settings, database: Database) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        intents.members = True
        intents.reactions = True
        super().__init__(
            command_prefix=settings.command_prefix,
            intents=intents,
            help_command=commands.DefaultHelpCommand(dm_help=False),
            allowed_mentions=discord.AllowedMentions(
                everyone=False, roles=False, users=True, replied_user=False
            ),
        )
        self.settings = settings
        self.database = database
        self.service = CommunityHelperService(database, settings)
        self.limiter = SubmissionLimiter(settings.submissions_per_minute)
        self._register_commands()

    async def setup_hook(self) -> None:
        await asyncio.to_thread(self.database.initialize)
        self.cleanup_loop.change_interval(seconds=self.settings.cleanup_interval_seconds)
        self.cleanup_loop.start()

    async def close(self) -> None:
        self.cleanup_loop.cancel()
        await super().close()

    async def on_ready(self) -> None:
        assert self.user is not None
        LOGGER.info(
            "Connected as %s (%s) in %d guild(s)", self.user, self.user.id, len(self.guilds)
        )

    async def on_command_error(
        self, context: commands.Context[Any], error: commands.CommandError
    ) -> None:
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.MissingPermissions):
            await context.reply("You need the **Manage Server** permission to do that.")
            return
        if isinstance(error, commands.NoPrivateMessage):
            await context.reply("This command can only be used in a server.")
            return
        if isinstance(error, commands.BadArgument):
            await context.reply(f"I couldn't understand that command: {error}")
            return
        LOGGER.error("Command failed", exc_info=error)
        await context.reply("Something went wrong. The error was logged for an administrator.")

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.guild is None:
            return
        await self.process_commands(message)
        if message.content.startswith(self.settings.command_prefix):
            return
        if not isinstance(message.channel, discord.TextChannel):
            return
        is_source = await asyncio.to_thread(
            self.service.is_source_channel,
            message.guild.id,
            message.channel.id,
            message.channel.name,
        )
        if not is_source:
            return

        now = utc_now()
        if message.reference is None or message.reference.message_id is None:
            if is_question_message(message.content):
                await asyncio.to_thread(
                    self.database.register_question,
                    message_id=message.id,
                    guild_id=message.guild.id,
                    channel_id=message.channel.id,
                    author_id=message.author.id,
                    content=message.content,
                    now=now,
                    ttl_hours=self.settings.question_ttl_hours,
                )
            return

        if not message.content.strip():
            return
        existing = await asyncio.to_thread(
            self.database.get_validation_for_answer,
            message.guild.id,
            message.id,
        )
        if existing is not None:
            await message.add_reaction("📨")
            return
        loop_now = asyncio.get_running_loop().time()
        if not self.limiter.allow(message.guild.id, message.author.id, loop_now):
            await message.reply("You're submitting answers too quickly. Please wait a minute.")
            return

        question = await asyncio.to_thread(
            self.database.get_question,
            message.reference.message_id,
            message.guild.id,
            now=now,
        )
        if question is None:
            try:
                referenced = await message.channel.fetch_message(message.reference.message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
            if referenced.author.bot or not is_question_message(referenced.content):
                return
            question = await asyncio.to_thread(
                self.database.register_question,
                message_id=referenced.id,
                guild_id=message.guild.id,
                channel_id=message.channel.id,
                author_id=referenced.author.id,
                content=referenced.content,
                now=referenced.created_at,
                ttl_hours=self.settings.question_ttl_hours,
            )
            if question.expires_at <= now:
                return

        validation_channel = await self.validation_channel(message.guild)
        if validation_channel is None:
            LOGGER.warning("No validation channel configured for guild %s", message.guild.id)
            await message.reply(
                "I can't submit this yet: an administrator must configure "
                f"`{self.settings.command_prefix}helper validation #channel`."
            )
            return

        provisional = self.validation_embed(
            question.content, message.content, str(message.author), ValidationStatus.PENDING, 0, 0
        )
        validation_message = await validation_channel.send(embed=provisional)
        snapshot = await asyncio.to_thread(
            self.database.create_validation,
            validation_message_id=validation_message.id,
            guild_id=message.guild.id,
            question=question,
            answer_message_id=message.id,
            answer_author_id=message.author.id,
            answer_author_tag=str(message.author),
            answer=message.content,
            now=now,
            ttl_hours=self.settings.validation_ttl_hours,
        )
        if snapshot.validation_message_id != validation_message.id:
            await validation_message.delete()
            await message.add_reaction("📨")
            return
        await validation_message.edit(embed=self.snapshot_embed(snapshot))
        await validation_message.add_reaction(APPROVE_EMOJI)
        await validation_message.add_reaction(REJECT_EMOJI)
        await message.add_reaction("📨")

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        if self.user is None or payload.user_id == self.user.id or payload.guild_id is None:
            return
        emoji = str(payload.emoji)
        if emoji not in (APPROVE_EMOJI, REJECT_EMOJI):
            return
        snapshot = await asyncio.to_thread(self.database.get_validation, payload.message_id)
        if snapshot is None or snapshot.guild_id != payload.guild_id:
            return
        guild = self.get_guild(payload.guild_id)
        if guild is None:
            return
        member = payload.member or guild.get_member(payload.user_id)
        if member is None:
            try:
                member = await guild.fetch_member(payload.user_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        if not await self.is_manager(member):
            await self.remove_user_reaction(payload, member)
            return

        choice = VoteChoice.APPROVE if emoji == APPROVE_EMOJI else VoteChoice.REJECT
        result = await asyncio.to_thread(
            self.database.cast_vote,
            validation_message_id=payload.message_id,
            user_id=payload.user_id,
            choice=choice,
            threshold=self.settings.approval_threshold,
            now=utc_now(),
            confirmation_seconds=self.settings.rejection_confirmation_seconds,
            category_ttl_hours=self.settings.category_ttl_hours,
        )
        opposite = REJECT_EMOJI if choice is VoteChoice.APPROVE else APPROVE_EMOJI
        await self.remove_named_reaction(payload.channel_id, payload.message_id, opposite, member)
        if result.validation:
            await self.refresh_validation_message(result.validation)
        if choice is VoteChoice.REJECT and result.accepted:
            await self.send_rejection_confirmation(payload.channel_id, payload.message_id, member)
        await self.handle_transition(result)

    async def on_raw_reaction_remove(self, payload: discord.RawReactionActionEvent) -> None:
        if self.user is None or payload.user_id == self.user.id or payload.guild_id is None:
            return
        emoji = str(payload.emoji)
        if emoji not in (APPROVE_EMOJI, REJECT_EMOJI):
            return
        snapshot = await asyncio.to_thread(self.database.get_validation, payload.message_id)
        if snapshot is None:
            return
        choice = VoteChoice.APPROVE if emoji == APPROVE_EMOJI else VoteChoice.REJECT
        result = await asyncio.to_thread(
            self.database.remove_vote,
            validation_message_id=payload.message_id,
            user_id=payload.user_id,
            choice=choice,
            threshold=self.settings.approval_threshold,
            now=utc_now(),
            category_ttl_hours=self.settings.category_ttl_hours,
        )
        if result.validation:
            await self.refresh_validation_message(result.validation)
        await self.handle_transition(result)

    async def on_interaction(self, interaction: discord.Interaction) -> None:
        custom_id = (interaction.data or {}).get("custom_id")
        if not isinstance(custom_id, str) or not custom_id.startswith("ch:"):
            return
        parts = custom_id.split(":")
        if len(parts) == 5 and parts[:3] == ["ch", "reject", "confirm"]:
            await self.resolve_rejection(interaction, int(parts[3]), int(parts[4]), True)
        elif len(parts) == 5 and parts[:3] == ["ch", "reject", "cancel"]:
            await self.resolve_rejection(interaction, int(parts[3]), int(parts[4]), False)
        elif len(parts) == 4 and parts[:3] == ["ch", "category", "general"]:
            await self.finish_category(interaction, int(parts[3]), "General", "")
        elif (
            len(parts) == 4
            and parts[:3] == ["ch", "category", "custom"]
            and await self.can_choose_category(interaction, int(parts[3]))
        ):
            await interaction.response.send_modal(CategoryModal(self, int(parts[3])))

    async def resolve_rejection(
        self,
        interaction: discord.Interaction,
        validation_message_id: int,
        expected_user_id: int,
        confirm: bool,
    ) -> None:
        if interaction.user.id != expected_user_id:
            await interaction.response.send_message(
                "These buttons belong to another reviewer.", ephemeral=True
            )
            return
        if confirm:
            result = await asyncio.to_thread(
                self.database.confirm_rejection,
                validation_message_id=validation_message_id,
                user_id=interaction.user.id,
                now=utc_now(),
                threshold=self.settings.approval_threshold,
                category_ttl_hours=self.settings.category_ttl_hours,
            )
        else:
            result = await asyncio.to_thread(
                self.database.cancel_rejection,
                validation_message_id=validation_message_id,
                user_id=interaction.user.id,
                threshold=self.settings.approval_threshold,
                now=utc_now(),
                category_ttl_hours=self.settings.category_ttl_hours,
            )
        text = {
            "rejection_confirmed": "Rejection confirmed. The answer is invalidated.",
            "rejection_cancelled": "Rejection cancelled.",
            "confirmation_expired": "That confirmation expired; the rejection was removed.",
        }.get(result.reason, "That action is no longer available.")
        await interaction.response.edit_message(content=text, view=None)
        if result.validation:
            await self.refresh_validation_message(result.validation)
        await self.handle_transition(result)

    async def finish_category(
        self,
        interaction: discord.Interaction,
        validation_message_id: int,
        category: str,
        tags: str,
    ) -> None:
        if not await self.can_choose_category(interaction, validation_message_id):
            return
        result = await asyncio.to_thread(
            self.database.finalize_approved,
            validation_message_id=validation_message_id,
            category=category,
            tags=tags,
            now=utc_now(),
        )
        message = (
            "Answer approved and saved to the library."
            if result.accepted
            else "That answer can no longer be categorized."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
        if result.validation:
            await self.refresh_validation_message(result.validation)

    async def can_choose_category(
        self, interaction: discord.Interaction, validation_message_id: int
    ) -> bool:
        snapshot = await asyncio.to_thread(self.database.get_validation, validation_message_id)
        allowed = snapshot is not None and (
            interaction.user.id == snapshot.answer_author_id
            or isinstance(interaction.user, discord.Member)
            and await self.is_manager(interaction.user)
        )
        if not allowed:
            if not interaction.response.is_done():
                await interaction.response.send_message(
                    "Only the answer author or a Community Manager can choose this.", ephemeral=True
                )
            return False
        return True

    async def handle_transition(self, result: TransitionResult) -> None:
        if not result.status_changed or result.validation is None:
            return
        if result.validation.status is ValidationStatus.AWAITING_CATEGORY:
            await self.send_category_prompt(result.validation)

    async def send_rejection_confirmation(
        self, channel_id: int, validation_message_id: int, member: discord.Member
    ) -> None:
        channel = self.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        view = discord.ui.View(timeout=self.settings.rejection_confirmation_seconds)
        view.add_item(
            discord.ui.Button(
                label="Confirm rejection",
                style=discord.ButtonStyle.danger,
                custom_id=f"ch:reject:confirm:{validation_message_id}:{member.id}",
            )
        )
        view.add_item(
            discord.ui.Button(
                label="Cancel",
                style=discord.ButtonStyle.secondary,
                custom_id=f"ch:reject:cancel:{validation_message_id}:{member.id}",
            )
        )
        await channel.send(
            f"{member.mention}, confirm this rejection within "
            f"{self.settings.rejection_confirmation_seconds} seconds.",
            view=view,
            delete_after=self.settings.rejection_confirmation_seconds + 15,
        )

    async def send_category_prompt(self, snapshot: ValidationSnapshot) -> None:
        channel = self.get_channel(snapshot.original_channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        view = discord.ui.View(timeout=None)
        view.add_item(
            discord.ui.Button(
                label="Save as General",
                style=discord.ButtonStyle.success,
                custom_id=f"ch:category:general:{snapshot.validation_message_id}",
            )
        )
        view.add_item(
            discord.ui.Button(
                label="Choose category and tags",
                style=discord.ButtonStyle.primary,
                custom_id=f"ch:category:custom:{snapshot.validation_message_id}",
            )
        )
        prompt = await channel.send(
            f"<@{snapshot.answer_author_id}>, your answer received "
            f"{snapshot.approval_count} approvals. Choose how to save it:",
            view=view,
        )
        await asyncio.to_thread(
            self.database.set_category_prompt_message,
            snapshot.validation_message_id,
            prompt.id,
            now=utc_now(),
        )

    async def validation_channel(self, guild: discord.Guild) -> discord.TextChannel | None:
        config = await asyncio.to_thread(self.service.guild_config, guild.id)
        if config.validation_channel_id:
            channel = guild.get_channel(config.validation_channel_id)
            if isinstance(channel, discord.TextChannel):
                return channel
        return discord.utils.get(guild.text_channels, name=self.settings.validation_channel_name)

    async def is_manager(self, member: discord.Member) -> bool:
        config = await asyncio.to_thread(self.service.guild_config, member.guild.id)
        if config.manager_role_id:
            return any(role.id == config.manager_role_id for role in member.roles)
        return any(role.name == self.settings.manager_role_name for role in member.roles)

    async def refresh_validation_message(self, snapshot: ValidationSnapshot) -> None:
        channel = await self.get_channel_by_guild(snapshot.guild_id)
        if channel is None:
            return
        try:
            message = await channel.fetch_message(snapshot.validation_message_id)
            await message.edit(embed=self.snapshot_embed(snapshot))
            if snapshot.status is not ValidationStatus.PENDING:
                await message.clear_reactions()
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            LOGGER.warning(
                "Could not refresh validation message %s", snapshot.validation_message_id
            )

    async def get_channel_by_guild(self, guild_id: int) -> discord.TextChannel | None:
        guild = self.get_guild(guild_id)
        if guild is None:
            return None
        config = await asyncio.to_thread(self.service.guild_config, guild_id)
        channel = (
            guild.get_channel(config.validation_channel_id)
            if config.validation_channel_id
            else None
        )
        if isinstance(channel, discord.TextChannel):
            return channel
        return discord.utils.get(guild.text_channels, name=self.settings.validation_channel_name)

    async def remove_user_reaction(
        self, payload: discord.RawReactionActionEvent, member: discord.Member
    ) -> None:
        await self.remove_named_reaction(
            payload.channel_id, payload.message_id, str(payload.emoji), member
        )

    async def remove_named_reaction(
        self, channel_id: int, message_id: int, emoji: str, member: discord.Member
    ) -> None:
        channel = self.get_channel(channel_id)
        if not isinstance(channel, discord.TextChannel):
            return
        try:
            message = await channel.fetch_message(message_id)
            await message.remove_reaction(emoji, member)
        except (discord.NotFound, discord.Forbidden, discord.HTTPException):
            pass

    @staticmethod
    def validation_embed(
        question: str,
        answer: str,
        author: str,
        status: ValidationStatus,
        approvals: int,
        rejections: int,
    ) -> discord.Embed:
        colours = {
            ValidationStatus.PENDING: discord.Colour.gold(),
            ValidationStatus.AWAITING_CATEGORY: discord.Colour.blue(),
            ValidationStatus.APPROVED: discord.Colour.green(),
            ValidationStatus.REJECTED: discord.Colour.red(),
            ValidationStatus.EXPIRED: discord.Colour.dark_grey(),
        }
        embed = discord.Embed(title="Answer validation", colour=colours[status])
        embed.add_field(name="Question", value=clipped(question, 1024) or "(empty)", inline=False)
        embed.add_field(
            name="Proposed answer", value=clipped(answer, 1024) or "(empty)", inline=False
        )
        embed.add_field(name="Author", value=clipped(author, 1024), inline=False)
        embed.add_field(name="Status", value=status.value.replace("_", " ").title(), inline=True)
        embed.add_field(name="Approvals", value=str(approvals), inline=True)
        embed.add_field(name="Rejections", value=str(rejections), inline=True)
        if status is ValidationStatus.PENDING:
            embed.set_footer(
                text=(
                    "Community Managers: react ✅ to approve or ❌ to start rejection confirmation."
                )
            )
        return embed

    def snapshot_embed(self, snapshot: ValidationSnapshot) -> discord.Embed:
        return self.validation_embed(
            snapshot.original_question,
            snapshot.answer,
            snapshot.answer_author_tag,
            snapshot.status,
            snapshot.approval_count,
            snapshot.rejection_count,
        )

    @tasks.loop(seconds=60)
    async def cleanup_loop(self) -> None:
        changed = await asyncio.to_thread(
            self.database.cleanup,
            now=utc_now(),
            threshold=self.settings.approval_threshold,
            category_ttl_hours=self.settings.category_ttl_hours,
        )
        for snapshot in changed:
            await self.refresh_validation_message(snapshot)
            if (
                snapshot.status is ValidationStatus.AWAITING_CATEGORY
                and snapshot.category_prompt_message_id is None
            ):
                await self.send_category_prompt(snapshot)

    @cleanup_loop.before_loop
    async def before_cleanup(self) -> None:
        await self.wait_until_ready()

    def _register_commands(self) -> None:
        @self.command(name="ranking")
        @commands.guild_only()
        async def ranking(context: commands.Context[Any]) -> None:
            assert context.guild is not None
            start, end = await asyncio.to_thread(self.service.week_bounds, context.guild.id)
            entries = await asyncio.to_thread(
                self.database.get_ranking, context.guild.id, start, end
            )
            if not entries:
                await context.reply("No ranked answers yet this week.")
                return
            lines = [
                f"**{index}.** <@{entry.user_id}> — **{entry.score} points** "
                f"({entry.approved_count} approved, {entry.rejected_count} rejected)"
                for index, entry in enumerate(entries[:15], 1)
            ]
            await context.reply("## Weekly ranking\n" + "\n".join(lines))

        @self.command(name="library")
        @commands.guild_only()
        async def library(context: commands.Context[Any], *, query: str | None = None) -> None:
            assert context.guild is not None
            search, category = parse_library_query(query)
            answers = await asyncio.to_thread(
                self.database.list_answers,
                guild_id=context.guild.id,
                query=search,
                category=category,
            )
            if not answers:
                await context.reply("No matching answers were found.")
                return
            stats = await asyncio.to_thread(self.database.get_library_stats, context.guild.id)
            embed = discord.Embed(
                title="Answer library",
                description=(
                    f"{stats.answers} answers · {stats.categories} categories · "
                    f"{stats.authors} contributors"
                ),
                colour=discord.Colour.blurple(),
            )
            for saved in answers:
                embed.add_field(
                    name=f"#{saved.id} · {saved.category} · {clipped(saved.question, 120)}",
                    value=(
                        f"{clipped(saved.answer, 260)}\n"
                        f"By <@{saved.author_id}> · ✅ {saved.approvals} approvals"
                    ),
                    inline=False,
                )
            embed.set_footer(text="Use !answer <id> for the full entry or !library cat:<category>.")
            await context.reply(embed=embed)

        @self.command(name="answer")
        @commands.guild_only()
        async def answer(context: commands.Context[Any], answer_id: int) -> None:
            assert context.guild is not None
            saved = await asyncio.to_thread(self.database.get_answer, context.guild.id, answer_id)
            if saved is None:
                await context.reply("That answer does not exist in this server's library.")
                return
            embed = discord.Embed(
                title=f"Library answer #{saved.id}", colour=discord.Colour.blurple()
            )
            embed.add_field(name="Question", value=clipped(saved.question, 1024), inline=False)
            embed.add_field(name="Answer", value=clipped(saved.answer, 1024), inline=False)
            embed.add_field(name="Category", value=saved.category, inline=True)
            embed.add_field(name="Tags", value=saved.tags or "None", inline=True)
            embed.add_field(name="Author", value=f"<@{saved.author_id}>", inline=True)
            embed.add_field(name="Approvals", value=str(saved.approvals), inline=True)
            await context.reply(embed=embed)

        @self.command(name="categories")
        @commands.guild_only()
        async def categories(context: commands.Context[Any]) -> None:
            assert context.guild is not None
            values = await asyncio.to_thread(self.database.list_categories, context.guild.id)
            await context.reply("**Categories:** " + ", ".join(values))

        @self.group(name="helper", invoke_without_command=True)
        @commands.guild_only()
        @commands.has_guild_permissions(manage_guild=True)
        async def helper(context: commands.Context[Any]) -> None:
            await helper_status(context)

        @helper.command(name="status")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_status(context: commands.Context[Any]) -> None:
            assert context.guild is not None
            config = await asyncio.to_thread(self.service.guild_config, context.guild.id)
            sources = (
                ", ".join(f"<#{item}>" for item in config.source_channel_ids)
                or "automatic name matching"
            )
            validation = (
                f"<#{config.validation_channel_id}>"
                if config.validation_channel_id
                else f"#{self.settings.validation_channel_name} (name fallback)"
            )
            role = (
                f"<@&{config.manager_role_id}>"
                if config.manager_role_id
                else f"{self.settings.manager_role_name} (name fallback)"
            )
            await context.reply(
                f"**Validation:** {validation}\n"
                f"**Manager role:** {role}\n"
                f"**Sources:** {sources}\n"
                f"**Ranking timezone:** {config.timezone}\n"
                f"**Approvals required:** {self.settings.approval_threshold}"
            )

        @helper.command(name="validation")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_validation(
            context: commands.Context[Any], channel: discord.TextChannel
        ) -> None:
            assert context.guild is not None
            await asyncio.to_thread(
                self.database.set_guild_options,
                context.guild.id,
                default_timezone=self.settings.default_timezone,
                validation_channel_id=channel.id,
            )
            await context.reply(f"Validation channel set to {channel.mention}.")

        @helper.command(name="role")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_role(context: commands.Context[Any], role: discord.Role) -> None:
            assert context.guild is not None
            await asyncio.to_thread(
                self.database.set_guild_options,
                context.guild.id,
                default_timezone=self.settings.default_timezone,
                manager_role_id=role.id,
            )
            await context.reply(f"Community Manager role set to {role.mention}.")

        @helper.group(name="source", invoke_without_command=True)
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_source(context: commands.Context[Any]) -> None:
            await context.reply(
                f"Use `{self.settings.command_prefix}helper source add #channel` "
                "or `remove #channel`."
            )

        @helper_source.command(name="add")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_source_add(
            context: commands.Context[Any], channel: discord.TextChannel
        ) -> None:
            assert context.guild is not None
            await asyncio.to_thread(
                self.database.add_source_channel,
                context.guild.id,
                channel.id,
                self.settings.default_timezone,
            )
            await context.reply(f"Added {channel.mention} as a question source.")

        @helper_source.command(name="remove")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_source_remove(
            context: commands.Context[Any], channel: discord.TextChannel
        ) -> None:
            assert context.guild is not None
            await asyncio.to_thread(
                self.database.remove_source_channel,
                context.guild.id,
                channel.id,
                self.settings.default_timezone,
            )
            await context.reply(f"Removed {channel.mention} from the configured sources.")

        @helper.command(name="timezone")
        @commands.has_guild_permissions(manage_guild=True)
        async def helper_timezone(context: commands.Context[Any], timezone: str) -> None:
            assert context.guild is not None
            try:
                timezone = self.service.validate_timezone(timezone)
            except ValueError as error:
                await context.reply(str(error))
                return
            await asyncio.to_thread(
                self.database.set_guild_options,
                context.guild.id,
                default_timezone=self.settings.default_timezone,
                timezone=timezone,
            )
            await context.reply(f"Weekly ranking timezone set to `{timezone}`.")


def build_bot(settings: Settings) -> CommunityHelperBot:
    return CommunityHelperBot(settings, Database(settings.database_path))
