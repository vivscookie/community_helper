import os
import sqlite3
import asyncio
from datetime import datetime, timedelta
from dotenv import load_dotenv
import discord
from discord.ext import commands

load_dotenv()

# Configurations
SOURCE_CHANNELS = ['question-desk', 'balcao-de-perguntas']
VALIDATION_CHANNEL_NAME = 'answer-validation'
MIN_APPROVALS = 3
COMMUNITY_MANAGER_ROLE_NAME = 'Community Manager'
EMOJI_APPROVE = '✅'
EMOJI_REJECT = '❌'

# Intents
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
intents.reactions = True

bot = commands.Bot(command_prefix='!', intents=intents)

# --- SQLite Database ---
DB_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'library.db')


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            question TEXT NOT NULL,
            answer TEXT NOT NULL,
            category TEXT DEFAULT 'General',
            tags TEXT,
            author_id TEXT NOT NULL,
            author_tag TEXT,
            guild_id TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            message_id TEXT NOT NULL,
            approvals INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    cursor.execute('''
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE NOT NULL,
            description TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # Default categories
    default_categories = ['General', 'Technical', 'Rules', 'Events', 'FAQ']
    for cat in default_categories:
        cursor.execute('INSERT OR IGNORE INTO categories (name) VALUES (?)', (cat,))
    
    conn.commit()
    conn.close()
    print('[DB] Database initialized.')


# --- In-memory structures ---
pending_questions = {}
discord_validations = {}
weekly_rankings = {}


# --- Helper functions ---


def get_guild_ranking(guild_id):
    if guild_id not in weekly_rankings:
        weekly_rankings[guild_id] = {}
    return weekly_rankings[guild_id]


def update_user_stats(guild_id, user_id, approved=False, rejected=False):
    ranking = get_guild_ranking(guild_id)
    if user_id not in ranking:
        ranking[user_id] = {'approved_count': 0, 'rejected_count': 0, 'total_answers': 0}
    stats = ranking[user_id]
    stats['total_answers'] += 1
    if approved:
        stats['approved_count'] += 1
    if rejected:
        stats['rejected_count'] += 1


def format_leaderboard(guild_id):
    ranking = get_guild_ranking(guild_id)
    if not ranking:
        return 'No answers validated this week yet.'
    
    sorted_ranking = sorted(
        ranking.items(),
        key=lambda x: x[1]['approved_count'] * 2 - x[1]['rejected_count'],
        reverse=True
    )
    
    lines = []
    for idx, (user_id, stats) in enumerate(sorted_ranking):
        medal = {0: '🥇', 1: '🥈', 2: '🥉'}.get(idx, '•')
        lines.append(
            f"{medal} <@{user_id}> — ✅ {stats['approved_count']} | "
            f"❌ {stats['rejected_count']} | Total: {stats['total_answers']}"
        )
    return '\n'.join(lines)


async def is_community_manager(member):
    return any(role.name == COMMUNITY_MANAGER_ROLE_NAME for role in member.roles)


def get_validation_status(vdata):
    approvals = vdata.get('approvals', [])
    rejections = vdata.get('rejections', [])
    confirmed_rejection = vdata.get('confirmed_rejection', False)
    
    return {
        'approval_count': len(approvals),
        'rejection_count': len(rejections),
        'is_approved': len(approvals) >= MIN_APPROVALS and not confirmed_rejection,
        'is_rejected': confirmed_rejection,
        'is_pending': not confirmed_rejection and len(approvals) < MIN_APPROVALS,
        'approvals': approvals,
        'rejections': rejections,
    }


def update_validation_embed(embed, vdata):
    status = get_validation_status(vdata)
    
    if status['is_rejected']:
        status_text = '❌ **Rejected**'
        color = discord.Color.red()
    elif status['is_approved']:
        status_text = '✅ **Approved**'
        color = discord.Color.green()
    else:
        status_text = '⏳ **Pending**'
        color = discord.Color.blue()
    
    approvals_list = ', '.join(f'<@{uid}>' for uid in status['approvals']) or 'None yet'
    rejections_list = ', '.join(f'<@{uid}>' for uid in status['rejections']) or 'None yet'
    
    embed.color = color
    embed.title = f"Answer for Validation {status['is_approved'] and '✅' or status['is_rejected'] and '❌' or '⏳'}"
    
    embed.clear_fields()
    embed.add_field(name='Original Question', value=vdata['original_question'][:1024] or '...', inline=False)
    embed.add_field(name='Proposed Answer', value=vdata['answer'][:1024] or '...', inline=False)
    embed.add_field(name='Source Channel', value=f"<#{vdata['original_channel_id']}>", inline=False)
    embed.add_field(name='Answer Author', value=f"<@{vdata['answer_author_id']}>", inline=False)
    embed.add_field(name='Status', value=status_text, inline=False)
    embed.add_field(name=f"Approvals ({status['approval_count']}/{MIN_APPROVALS})", value=approvals_list, inline=True)
    embed.add_field(name=f"Rejections ({status['rejection_count']})", value=rejections_list, inline=True)
    embed.add_field(
        name='Rules',
        value=f'Minimum {MIN_APPROVALS} approvals from Community Managers. A confirmed rejection invalidates the answer.',
        inline=False
    )
    return embed


# --- Bot Events ---


@bot.event
async def on_ready():
    print(f'Bot logged in as {bot.user}')
    init_db()


@bot.event
async def on_message(message):
    if message.author.bot or not message.guild:
        return
    
    # Check if channel name contains any of the source channel names
    channel_name = message.channel.name
    if not any(name in channel_name for name in SOURCE_CHANNELS):
        await bot.process_commands(message)
        return
    
    content = message.content.strip()
    
    # If it's a question (ends with ?)
    if content.endswith('?'):
        pending_questions[message.id] = {
            'question': content,
            'channel_id': message.channel.id,
            'guild_id': message.guild.id,
            'author_id': message.author.id,
            'timestamp': datetime.now(),
        }
        print(f'[QUESTION] Registered: {message.id}')
        await bot.process_commands(message)
        return
    
    # If it's an answer (reply)
    if message.reference and message.reference.message_id:
        ref_id = message.reference.message_id
        original = pending_questions.get(ref_id)
        if not original:
            await bot.process_commands(message)
            return
        
        validation_channel = discord.utils.get(
            message.guild.text_channels,
            name=VALIDATION_CHANNEL_NAME
        )
        if not validation_channel:
            print('[WARNING] Validation channel not found.')
            await bot.process_commands(message)
            return
        
        embed = discord.Embed(
            title='Answer for Validation ⏳',
            color=discord.Color.blue(),
            timestamp=datetime.now()
        )
        embed.add_field(name='Original Question', value=original['question'][:1024], inline=False)
        embed.add_field(name='Proposed Answer', value=content[:1024], inline=False)
        embed.add_field(name='Source Channel', value=f'<#{message.channel.id}>', inline=False)
        embed.add_field(name='Answer Author', value=f'<@{message.author.id}>', inline=False)
        embed.add_field(name='Status', value='⏳ **Pending**', inline=False)
        embed.add_field(name=f'Approvals (0/{MIN_APPROVALS})', value='None yet', inline=True)
        embed.add_field(name='Rejections (0)', value='None yet', inline=True)
        embed.add_field(
            name='Rules',
            value=f'Minimum {MIN_APPROVALS} approvals from Community Managers. A confirmed rejection invalidates the answer.',
            inline=False
        )
        embed.set_footer(text=f'Answer ID: {message.id} | Question ID: {ref_id}')
        
        try:
            validation_msg = await validation_channel.send(embed=embed)
            await validation_msg.add_reaction('✅')
            await validation_msg.add_reaction('❌')
            
            discord_validations[validation_msg.id] = {
                'answer': content,
                'original_question_id': ref_id,
                'original_question': original['question'],
                'original_channel_id': message.channel.id,
                'guild_id': message.guild.id,
                'answer_author_id': message.author.id,
                'answer_author_tag': str(message.author),
                'answer_message_id': message.id,
                'timestamp': datetime.now(),
                'approvals': [],
                'rejections': [],
                'confirmed_rejection': False,
                'awaiting_confirmation': set(),
            }
            print(f'[VALIDATION] Answer {message.id} sent for validation.')
        except Exception as e:
            print(f'[ERROR] Sending for validation: {e}')
    
    await bot.process_commands(message)

@bot.event
async def on_raw_reaction_add(payload):
    if payload.user_id == bot.user.id:
        return
    
    vdata = discord_validations.get(payload.message_id)
    if not vdata:
        return
    
    channel = bot.get_channel(payload.channel_id)
    if not channel or channel.name != VALIDATION_CHANNEL_NAME:
        return
    
    emoji = str(payload.emoji)
    if emoji not in ('✅', '❌'):
        return
    
    guild = bot.get_guild(payload.guild_id)
    if not guild:
        return
    
    member = guild.get_member(payload.user_id)
    if not member:
        try:
            member = await guild.fetch_member(payload.user_id)
        except:
            return
    
    if not await is_community_manager(member):
        try:
            msg = await channel.fetch_message(payload.message_id)
            await msg.remove_reaction(emoji, member)
            await member.send('❌ Only Community Managers can validate answers.')
        except:
            pass
        return
    
    if vdata['confirmed_rejection']:
        try:
            msg = await channel.fetch_message(payload.message_id)
            await msg.remove_reaction(emoji, member)
        except:
            pass
        return
    
    status = get_validation_status(vdata)
    if status['is_approved']:
        try:
            msg = await channel.fetch_message(payload.message_id)
            await msg.remove_reaction(emoji, member)
        except:
            pass
        return
    
    try:
        msg = await channel.fetch_message(payload.message_id)
        
        if emoji == '✅':
            if payload.user_id in vdata['approvals']:
                await msg.remove_reaction(emoji, member)
                return
            
            if payload.user_id in vdata['rejections']:
                vdata['rejections'].remove(payload.user_id)
            
            vdata['approvals'].append(payload.user_id)
            print(f'[APPROVAL] {member} approved answer {vdata["answer_message_id"]}')
            
            update_validation_embed(msg.embeds[0], vdata)
            await msg.edit(embed=msg.embeds[0])
            
            status = get_validation_status(vdata)
            if status['is_approved']:
                # Approved - save to database
                await msg.reply(
                    f"✅ **Answer approved by consensus!** {status['approval_count']} Community Managers validated it.\n\n"
                    f"<@{vdata['answer_author_id']}>, the answer will be saved in the **General** category."
                )
                
                # Save to database
                conn = get_db()
                cursor = conn.cursor()
                cursor.execute('''
                    INSERT INTO answers (question, answer, category, tags, author_id, author_tag, guild_id, channel_id, message_id, approvals)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    vdata['original_question'], vdata['answer'], 'General', '',
                    vdata['answer_author_id'], vdata['answer_author_tag'],
                    vdata['guild_id'], vdata['original_channel_id'],
                    vdata['answer_message_id'], len(vdata['approvals'])
                ))
                conn.commit()
                conn.close()
                
                update_user_stats(vdata['guild_id'], vdata['answer_author_id'], approved=True)
                print(f'[APPROVED] Answer {vdata["answer_message_id"]} saved to library.')
                discord_validations.pop(payload.message_id, None)
        
        elif emoji == '❌':
            if payload.user_id in vdata['rejections']:
                await msg.remove_reaction(emoji, member)
                return
            
            if payload.user_id in vdata['awaiting_confirmation']:
                await msg.remove_reaction(emoji, member)
                return
            
            if payload.user_id in vdata['approvals']:
                vdata['approvals'].remove(payload.user_id)
            
            vdata['rejections'].append(payload.user_id)
            vdata['awaiting_confirmation'].add(payload.user_id)
            print(f'[REJECTION] {member} rejected answer {vdata["answer_message_id"]}')
            
            update_validation_embed(msg.embeds[0], vdata)
            await msg.edit(embed=msg.embeds[0])
            
            confirm_msg = await msg.reply(
                f'<@{payload.user_id}>, you rejected this answer. **Are you sure?**\n'
                f'React with ✅ to confirm rejection or ❌ to cancel.'
            )
            await confirm_msg.add_reaction('✅')
            await confirm_msg.add_reaction('❌')
            
            def check(reaction, user):
                return (
                    user.id == payload.user_id 
                    and reaction.message.id == confirm_msg.id 
                    and str(reaction.emoji) in ('✅', '❌')
                )
            
            try:
                reaction, user = await bot.wait_for('reaction_add', timeout=120.0, check=check)
                
                if str(reaction.emoji) == '✅':
                    vdata['confirmed_rejection'] = True
                    vdata['awaiting_confirmation'].discard(payload.user_id)
                    
                    update_user_stats(vdata['guild_id'], vdata['answer_author_id'], rejected=True)
                    
                    update_validation_embed(msg.embeds[0], vdata)
                    await msg.edit(embed=msg.embeds[0])
                    
                    await confirm_msg.edit(
                        content=f"❌ **Answer rejected!** <@{payload.user_id}> confirmed the rejection. "
                                f"The answer from <@{vdata['answer_author_id']}> has been invalidated."
                    )
                    print(f'[REJECTED] Answer {vdata["answer_message_id"]} rejected by {member} (confirmed).')
                    discord_validations.pop(payload.message_id, None)
                
                else:
                    vdata['awaiting_confirmation'].discard(payload.user_id)
                    if payload.user_id in vdata['rejections']:
                        vdata['rejections'].remove(payload.user_id)
                    
                    update_validation_embed(msg.embeds[0], vdata)
                    await msg.edit(embed=msg.embeds[0])
                    
                    await confirm_msg.edit(
                        content=f'✅ Rejection cancelled by <@{payload.user_id}>. Validation continues.'
                    )
                    print(f'[CANCELLED] Rejection cancelled by {member}.')
            
            except Exception as e:
                vdata['awaiting_confirmation'].discard(payload.user_id)
                if payload.user_id in vdata['rejections']:
                    vdata['rejections'].remove(payload.user_id)
                
                update_validation_embed(msg.embeds[0], vdata)
                await msg.edit(embed=msg.embeds[0])
                
                await confirm_msg.edit(
                    content=f'⏰ Time expired. Rejection from <@{payload.user_id}> automatically cancelled.'
                )
    
    except Exception as e:
        print(f'[ERROR] Processing validation: {e}')

# --- Commands ---


@bot.command(name='ranking')
async def ranking_cmd(ctx):
    leaderboard = format_leaderboard(ctx.guild.id)
    embed = discord.Embed(
        title='🏆 Weekly Helpers Ranking',
        description=leaderboard,
        color=discord.Color.gold(),
        timestamp=datetime.now()
    )
    embed.set_footer(text='Resets every Monday at 00:00')
    await ctx.reply(embed=embed)


@bot.command(name='library')
async def library_cmd(ctx, *, query=None):
    category = None
    search_term = None
    
    if query:
        parts = query.split()
        cat_part = [p for p in parts if p.startswith('cat:')]
        if cat_part:
            category = cat_part[0].replace('cat:', '')
            search_term = ' '.join([p for p in parts if not p.startswith('cat:')]).strip() or None
        else:
            search_term = query
    
    conn = get_db()
    cursor = conn.cursor()
    
    sql = 'SELECT * FROM answers WHERE guild_id = ?'
    params = [str(ctx.guild.id)]
    
    if search_term:
        sql += ' AND (question LIKE ? OR answer LIKE ? OR tags LIKE ?)'
        like = f'%{search_term}%'
        params.extend([like, like, like])
    
    if category:
        sql += ' AND category = ?'
        params.append(category)
    
    sql += ' ORDER BY created_at DESC LIMIT 10'
    
    cursor.execute(sql, params)
    answers = cursor.fetchall()
    
    cursor.execute('SELECT COUNT(*) as total, COUNT(DISTINCT category) as categories, COUNT(DISTINCT author_id) as authors FROM answers WHERE guild_id = ?', (str(ctx.guild.id),))
    stats = cursor.fetchone()
    
    cursor.execute('SELECT DISTINCT category FROM answers WHERE guild_id = ? ORDER BY category', (str(ctx.guild.id),))
    categories = [row[0] for row in cursor.fetchall()]
    
    conn.close()
    
    if not answers:
        await ctx.reply('📚 No answers found in the library.')
        return
    
    embed = discord.Embed(
        title='📚 Answer Library',
        description=f"**{stats['total']}** answers | **{stats['categories']}** categories | **{stats['authors']}** authors",
        color=discord.Color.purple()
    )
    embed.set_footer(text=f"Categories: {', '.join(categories) or 'None'} | Use !library <term> or !library cat:<category>")
    
    for idx, ans in enumerate(answers):
        question = ans['question'][:80] + '...' if len(ans['question']) > 80 else ans['question']
        answer = ans['answer'][:100] + '...' if len(ans['answer']) > 100 else ans['answer']
        embed.add_field(
            name=f"{idx + 1}. {question}",
            value=f"💡 {answer}\n📁 **{ans['category']}** | 👤 <@{ans['author_id']}> | ✅ {ans['approvals']} approvals",
            inline=False
        )
    
    await ctx.reply(embed=embed)


@bot.command(name='categories')
async def categories_cmd(ctx):
    conn = get_db()
    cursor = conn.cursor()
    
    cursor.execute('SELECT DISTINCT category FROM answers WHERE guild_id = ? ORDER BY category', (str(ctx.guild.id),))
    used_categories = [row[0] for row in cursor.fetchall()]
    
    cursor.execute('SELECT name FROM categories ORDER BY name')
    all_categories = [row[0] for row in cursor.fetchall()]
    
    conn.close()
    
    embed = discord.Embed(
        title='📁 Library Categories',
        description='\n'.join(f'• {c}' for c in used_categories) or 'No categories yet.',
        color=discord.Color.teal()
    )
    embed.add_field(name='Predefined Categories', value=', '.join(all_categories), inline=False)
    embed.set_footer(text='Use !library cat:<name> to filter by category')
    
    await ctx.reply(embed=embed)


@bot.command(name='answer')
async def answer_cmd(ctx, id: int):
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute('SELECT * FROM answers WHERE id = ? AND guild_id = ?', (id, str(ctx.guild.id)))
    ans = cursor.fetchone()
    conn.close()
    
    if not ans:
        await ctx.reply('❌ Answer not found.')
        return
    
    embed = discord.Embed(
        title=f'📖 Answer #{ans["id"]}',
        color=discord.Color.blue()
    )
    embed.add_field(name='❓ Question', value=ans['question'][:1024], inline=False)
    embed.add_field(name='💡 Answer', value=ans['answer'][:1024], inline=False)
    embed.add_field(name='📁 Category', value=ans['category'], inline=True)
    embed.add_field(name='🏷️ Tags', value=ans['tags'] or 'None', inline=True)
    embed.add_field(name='👤 Author', value=f'<@{ans["author_id"]}> ({ans["author_tag"]})', inline=True)
    embed.add_field(name='✅ Approvals', value=str(ans['approvals']), inline=True)
    embed.add_field(name='📅 Date', value=ans['created_at'], inline=True)
    embed.set_footer(text=f'ID: {ans["id"]} | Use !library to see more')
    
    await ctx.reply(embed=embed)


bot.run(os.getenv('DISCORD_TOKEN'))