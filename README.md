# Community Helper

Community Helper turns useful Discord replies into a reviewed, searchable answer library. It is designed for small Oracle Cloud VMs, uses Python's built-in SQLite support, and preserves workflow state across restarts.

## Behavior

- A message ending in `?` in a configured question channel is treated as a question.
- An answer must be a Discord reply to that question.
- The bot sends the answer to the validation channel.
- Only members with the configured Community Manager role can vote.
- Three approvals advance the answer to category selection.
- One rejection only invalidates the answer after the reviewer confirms it with a button. The confirmation expires after two minutes.
- Approved answers are stored with a category and optional tags.
- Weekly rankings are derived from stored outcomes and start every Monday in the server's configured timezone.
- Each Discord server has isolated configuration, answers, votes, and rankings.

All thresholds and expiry periods can be changed through environment variables. Server-specific channel, role, and timezone settings are changed inside Discord and persisted in SQLite.

## Discord setup

Create a bot application in the Discord Developer Portal and enable these **Privileged Gateway Intents**:

- Message Content Intent
- Server Members Intent

Invite it with permissions to view channels, send messages, embed links, add reactions, read message history, manage messages, and use external emoji if your server needs them. Do not grant Administrator unless your own policy requires it.

The zero-configuration naming defaults are:

- Validation channel: `answer-validation`
- Manager role: `Community Manager`
- Question channel suffixes: `question-desk` and `balcao-de-perguntas`

Emoji-prefixed channel names such as `💬-question-desk` are supported. Explicit IDs configured with `!helper` are safer if names change.

## Commands

User commands:

- `!ranking` — current Monday-to-Monday ranking
- `!library [search terms]` — find saved answers; add `cat:Technical` to filter
- `!answer <id>` — show one full saved answer
- `!categories` — list available categories
- `!help` — command help

Manage Server permission is required for configuration commands:

- `!helper status`
- `!helper validation #channel`
- `!helper role @role`
- `!helper source add #channel`
- `!helper source remove #channel`
- `!helper timezone America/Argentina/Buenos_Aires`

## Testing the pull request

Use this procedure before merging the production-ready branch into `main`. Testing should happen in a separate Discord test server with a newly rotated token and disposable data—not in the live community server.

### 1. Download the test branch

Run these commands in a terminal on the computer or Oracle VM that will run the test. Start from the **parent folder** where you want Git to create a new project folder; do not run them inside another `community_helper` checkout.

The branch must already be pushed to GitHub before this command will work:

```bash
git clone --branch codex/production-ready-python --single-branch \
  https://github.com/vivscookie/community_helper.git community-helper-test
cd community-helper-test
```

On Windows, open PowerShell, use `Set-Location` to enter the desired parent folder, and run the same `git clone` command on one line. A fresh clone is recommended because it cannot overwrite existing project files or data.

### 2. Configure the test Discord application

In the Discord Developer Portal:

1. Reset the bot token if the previous token appeared in any message, document, screenshot, log, or repository.
2. Enable **Message Content Intent** and **Server Members Intent**.
3. Invite the bot to a separate test server with the permissions listed in [Discord setup](#discord-setup).
4. Never send the token through Discord, a pull-request comment, or an issue.

Create the local environment file:

```bash
cp .env.example .env
```

On Windows PowerShell, use:

```powershell
Copy-Item .env.example .env
```

Open `.env` locally and replace only the `DISCORD_TOKEN` placeholder. The file is ignored by Git. Confirm that `MIN_APPROVALS=3` for the final acceptance test.

### 3. Start the test bot

From inside the fresh `community-helper-test` folder:

```bash
docker compose up -d --build
docker compose ps
docker compose logs --tail=100 bot
```

The container should become healthy and the bot should appear online. If it does not, use the troubleshooting section below; do not publish the contents of `.env`.

### 4. Configure the test server

Create or choose:

- A question channel, such as `💬-question-desk`
- A validation channel, such as `answer-validation`
- A `Community Manager` role
- Three different test members with that role for the three-approval test

From Discord, a member with **Manage Server** permission should run:

```text
!helper validation #answer-validation
!helper role @Community Manager
!helper source add #question-desk
!helper timezone America/Argentina/Buenos_Aires
!helper status
```

`!helper status` should show the selected channel, role, source, timezone, and three required approvals.

### 5. Acceptance checklist

Use fresh questions and answers for each independent scenario.

- [ ] A message not ending in `?` is ignored as a question.
- [ ] A question ending in `?` is registered without creating a validation immediately.
- [ ] A normal message that is not a Discord reply is not accepted as an answer.
- [ ] A reply to the question creates one embed in `answer-validation`.
- [ ] A member without the manager role cannot vote successfully.
- [ ] Removing or switching a manager reaction updates the stored vote correctly.
- [ ] Three different Community Managers approving advances the answer exactly once.
- [ ] The answer author or a manager can save it as General or enter a category and tags.
- [ ] `!library`, `!library <term>`, `!library cat:<category>`, `!categories`, and `!answer <id>` return the saved entry.
- [ ] `!ranking` shows the approved answer and uses the configured Monday-to-Monday timezone.
- [ ] On a new answer, pressing rejection and then **Cancel** lets validation continue.
- [ ] On a new answer, leaving the rejection confirmation untouched makes it expire without rejecting the answer.
- [ ] On a new answer, one manager pressing **Confirm rejection** invalidates it even if approvals exist.
- [ ] Repeating Discord events or clicking an old button does not save or score an answer twice.
- [ ] If available, configure a second test server and confirm its settings, library, and ranking are isolated.

### 6. Restart recovery test

Create another answer, give it one or two approvals, and restart the container:

```bash
docker compose restart bot
docker compose logs --tail=100 bot
```

After the bot returns online, add the remaining approval. The existing validation should continue normally and appear only once in the library and ranking.

### 7. Backup and recovery test

Only perform this with the disposable test database:

```bash
chmod +x scripts/*.sh
./scripts/backup.sh
```

Confirm that a verified file appears in `data/backups/`. Save one more test answer, then restore the earlier backup using the exact filename printed by the backup command:

```bash
./scripts/restore.sh data/backups/community-helper-YYYYMMDDTHHMMSSZ.db
```

The bot should return online, and the library should match the earlier backup. The restore procedure also creates a pre-restore safety copy.

On Windows PowerShell without a Bash environment, use the equivalent Docker commands:

```powershell
docker compose exec -T bot python -m community_helper.maintenance backup /app/data/library.db /app/data/backups
docker compose stop bot
docker compose run --rm --no-deps bot python -m community_helper.maintenance restore /app/data/backups/community-helper-YYYYMMDDTHHMMSSZ.db /app/data/library.db --confirm
docker compose up -d bot
```

### 8. Review and report

Review the pull-request files and record whether every acceptance item passed. If something fails, report:

- The checklist item and expected behavior
- What actually happened
- The approximate time and relevant Discord channel
- Sanitized output from `docker compose ps` and `docker compose logs --tail=200 bot`

Do **not** attach `.env`, the token, the SQLite database, backups, or unredacted user data. After testing, stop the bot with `docker compose down`; test data remains in `data/` unless intentionally removed.

Once the checklist passes and the pull request is approved, merge it into `main`. Merging updates GitHub but does not automatically update or restart the Oracle VM.

## Local development

Python 3.11 or newer is required.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e .
cp .env.example .env
# Put a newly rotated development token in .env
python -m community_helper
```

The application metadata pins direct dependencies; `requirements.lock` also pins the resolved runtime set used by CI and Docker.

On Windows PowerShell, activate with `.venv\Scripts\Activate.ps1` and copy with `Copy-Item .env.example .env`.

Offline verification does not require a Discord token:

```bash
python -m compileall -q src tests
python -m unittest discover -s tests -v
```

## Docker

```bash
cp .env.example .env
# Edit .env and insert the newly rotated Discord token
docker compose up -d --build
docker compose logs -f bot
```

The container has no network port because Discord bots make outbound connections. It runs as a non-root user with a read-only root filesystem. Persistent data is stored in `./data`. The deployment script builds that user with the VM account's numeric user/group IDs so the mounted directory remains writable without broad permissions.

## Oracle Cloud deployment

Recommended target: Oracle Linux 9 on `VM.Standard.E2.1.Micro` with Docker Engine and the Compose plugin installed.

If this is your first deployment, use the step-by-step [Oracle setup guide for beginners](ORACLE_SETUP_FOR_BEGINNERS.md). It starts with creating the VM and explains where every command runs, how to protect the token, what success looks like, and what to report if a step fails.

```bash
git clone https://github.com/vivscookie/community_helper.git
cd community_helper
cp .env.example .env
# Edit .env with the rotated token
chmod +x scripts/*.sh
./scripts/deploy-oracle.sh
```

The deployment script validates configuration, locks down local data permissions, builds the pinned Python image, and starts the bot. It deliberately does not install operating-system packages or modify firewall/SSH settings.

Useful operations:

```bash
docker compose ps
docker compose logs --tail=200 bot
docker compose restart bot
docker compose down
```

## Backup and recovery

Create an online, integrity-checked SQLite backup:

```bash
./scripts/backup.sh
```

Backups appear in `data/backups/`. Copy them to a different machine or storage service; a backup on the same VM does not protect against VM or disk loss.

Restore one backup (this briefly stops the bot and first preserves the current database):

```bash
./scripts/restore.sh data/backups/community-helper-YYYYMMDDTHHMMSSZ.db
```

Test recovery periodically on a disposable copy. Do not manually copy `library.db` while the bot is writing to it; use the backup command.

## Security and secrets

- Never commit `.env`, a bot token, the SQLite database, or backups.
- Rotate any token that has appeared in chat, logs, screenshots, or Git history before first launch.
- Use a separate Discord application/server for testing.
- Restrict VM SSH access and keep Oracle Linux, Docker, and dependencies patched.
- Treat database backups as private community data.

See [SECURITY.md](SECURITY.md) for reporting guidance.

## Troubleshooting

If the bot is offline, run `docker compose ps` and `docker compose logs --tail=200 bot`. A token error means the token must be replaced in `.env`; do not paste it into Discord or an issue.

If answers are not submitted, check `!helper status`, confirm the bot can see both channels, and verify the answer is a Discord reply to a question less than 24 hours old.

If votes are ignored, confirm the reviewer has the configured role and that the bot has Manage Messages permission to remove invalid or opposite reactions.

If the health check fails, create a backup if possible, stop the bot, and run SQLite recovery only on a copied database.
