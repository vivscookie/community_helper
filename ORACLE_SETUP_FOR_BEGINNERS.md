# Oracle setup, explained like you are five

This guide deploys the **test branch** of Community Helper to an Oracle Cloud Linux VM. You do not need to understand Docker or Python first. Follow one numbered section at a time and stop if a check does not match the expected result.

Use a separate Discord test server and disposable data until the pull request has passed its acceptance checklist.

## What you are building

Think of the setup as four boxes:

1. **Oracle VM:** a small computer that stays online in Oracle Cloud.
2. **Docker:** the program that runs the bot safely inside that computer.
3. **Project folder:** the bot files downloaded from GitHub.
4. **`.env` file:** a private local note containing the Discord token.

The token never belongs in GitHub, Discord chat, screenshots, or support messages.

## Before starting

You need:

- Access to the Oracle Cloud account and its Compute service
- A newly rotated Discord bot token
- The bot invited to a separate Discord test server
- Message Content Intent and Server Members Intent enabled in the Discord Developer Portal
- A terminal on your own computer: PowerShell on Windows, or Terminal on macOS/Linux

If an Oracle Linux VM already exists, find its public IP and skip to [Connect to the VM](#2-connect-to-the-vm).

## 1. Create the little Oracle computer

In the Oracle Cloud Console:

1. Open the main menu.
2. Select **Compute**, then **Instances**.
3. Select **Create instance**.
4. Name it something obvious, such as `community-helper-test`.
5. Choose an **Oracle Linux 9** image.
6. Choose `VM.Standard.E2.1.Micro` if it is available for the account. Confirm the price shown by Oracle before creating it; do not assume every account or region treats a shape as free.
7. Put it in a public subnet and enable **Assign a public IPv4 address**.
8. In the SSH key section, let Oracle generate a key pair or upload your existing public key.
9. If Oracle generates the keys, download the **private key immediately** and store it safely. Oracle cannot give it to you again later.
10. Create the instance and wait until its state says **Running**.
11. Copy the **Public IP address** from the instance details page.

The bot connects outward to Discord. It does **not** need ports `3000`, `80`, or `443` opened to the internet. Keep SSH port `22` available for administration and restrict its source to your own IP address when practical.

## 2. Connect to the VM

Replace the example key path and IP address with yours.

Windows PowerShell example:

```powershell
ssh -i "$HOME\Downloads\ssh-key.key" opc@203.0.113.10
```

macOS/Linux example:

```bash
chmod 600 ~/Downloads/ssh-key.key
ssh -i ~/Downloads/ssh-key.key opc@203.0.113.10
```

The first connection may ask whether you trust the host. Check that you used the correct Oracle IP, type `yes`, and press Enter.

You are inside the VM when the prompt looks similar to:

```text
[opc@community-helper-test ~]$
```

All commands in the next sections run **inside this SSH window**, not on your normal computer.

## 3. Install Git and Docker

First, check whether Docker is already ready:

```bash
git --version
docker --version
docker compose version
```

If all three commands print version numbers, skip to [Download the bot](#4-download-the-bot).

On a new Oracle Linux 9 VM, install Git and Docker with:

```bash
sudo dnf -y install git dnf-plugins-core
sudo dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
sudo dnf -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker
sudo usermod -aG docker opc
```

Docker publishes RPM packages for Enterprise Linux 9 through its CentOS repository. Oracle Linux is compatible with that package family, although Docker notes that derivative distributions are not formally tested by Docker. If installation fails, stop and report the exact error instead of trying unrelated installation scripts.

The group change takes effect at the next login. Disconnect:

```bash
exit
```

Connect again using the same `ssh` command from section 2. Then verify Docker:

```bash
docker run --rm hello-world
docker compose version
```

The first command should finish with a friendly Docker success message. If it says **permission denied**, disconnect and reconnect once more. Do not solve it by making Docker files world-writable.

## 4. Download the bot

While the pull request is being tested, download its branch:

```bash
git clone --branch production-ready-python --single-branch https://github.com/vivscookie/community_helper.git community-helper-test
cd community-helper-test
```

Confirm that you are in the right folder and branch:

```bash
git branch --show-current
ls
```

You should see `production-ready-python`, plus files such as `README.md`, `Dockerfile`, and `compose.yaml`.

## 5. Create the private token file

Make a private copy of the example configuration:

```bash
cp .env.example .env
nano .env
```

Find this line:

```text
DISCORD_TOKEN=replace-with-a-newly-rotated-token
```

Replace only the placeholder with the newly rotated token. Do not add quotes or spaces around it.

In `nano`:

1. Press `Ctrl+O` to save.
2. Press Enter to confirm the filename.
3. Press `Ctrl+X` to exit.

Protect the file and verify that Git ignores it:

```bash
chmod 600 .env
git status --short
```

`.env` must not appear in the Git status output. Never run a command that prints the token back to the screen.

## 6. Start the bot

Run:

```bash
chmod +x scripts/*.sh
./scripts/deploy-oracle.sh
```

The first build downloads Python and the required packages, so it takes longer than later starts.

Check the result:

```bash
docker compose ps
docker compose logs --tail=100 bot
```

Success looks like this:

- The service is `Up` and eventually `healthy`.
- The log says the bot connected to Discord.
- The bot appears online in the test Discord server.

To follow new logs live:

```bash
docker compose logs -f bot
```

Press `Ctrl+C` to stop watching the logs. This does **not** stop the bot.

## 7. Tell the bot which Discord channels to use

In the Discord test server, create or choose:

- A question channel, for example `💬-question-desk`
- A validation channel, for example `answer-validation`
- A role named `Community Manager`
- Three different test members with that role for the real three-approval test

A Discord member with **Manage Server** permission should run:

```text
!helper validation #answer-validation
!helper role @Community Manager
!helper source add #question-desk
!helper timezone America/Argentina/Buenos_Aires
!helper status
```

The final command should show the chosen validation channel, role, source channel, timezone, and three required approvals.

## 8. Perform the actual bot test

Open `README.md` on GitHub and follow **Testing the pull request → Acceptance checklist**. At minimum, verify:

1. Post a question ending in `?` in the question channel.
2. Reply to it with an answer.
3. Confirm that exactly one validation appears.
4. Approve it with three different Community Managers.
5. Choose a category and tags.
6. Find it with `!library` and `!answer <id>`.
7. Test rejection cancel, rejection expiry, and confirmed rejection with fresh answers.
8. Restart the bot during a pending validation and confirm it remembers the votes.

Restart command:

```bash
docker compose restart bot
```

## 9. Make a backup

Run:

```bash
./scripts/backup.sh
ls -lh data/backups
```

The script prints the verified backup filename. A copy on the same VM is useful for mistakes but does not protect against losing the VM; copy important backups somewhere private outside Oracle later.

## 10. Everyday commands

Run these inside the `community-helper-test` folder:

```bash
# Is it running?
docker compose ps

# What happened recently?
docker compose logs --tail=200 bot

# Restart it
docker compose restart bot

# Stop it while keeping the database
docker compose down

# Start it again
docker compose up -d

# Download branch updates and rebuild
git pull --ff-only origin production-ready-python
./scripts/deploy-oracle.sh
```

## If something goes wrong

Send the maintainer:

- Which numbered step failed
- The exact command that failed
- The error text
- Sanitized output from `docker compose ps`
- Sanitized output from `docker compose logs --tail=200 bot`

Never send `.env`, the token, `library.db`, backups, or unredacted community data.

Common meanings:

- **Authentication failed / improper token:** create a new Discord token and update `.env`.
- **Privileged intent error:** enable Message Content and Server Members intents in the Discord Developer Portal.
- **Permission denied while using Docker:** disconnect from SSH and reconnect so the `docker` group takes effect.
- **Validation channel not configured:** run the `!helper validation` command in Discord.
- **Bot is online but ignores messages:** check channel configuration, Discord permissions, and that the question ends in `?`.

## After the pull request is approved

Do not merge only because the bot appears online. Complete the acceptance checklist first. After the pull request is approved and merged, `main` becomes the official code. Merging GitHub does not automatically update or restart the Oracle VM.

For a clean production deployment after merging, follow the same guide using `main` in a fresh production folder and a production `.env`. Do not copy the disposable test database unless its contents are intentionally wanted.

## Official reference pages

- [Oracle: Creating an instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/launchinginstance.htm)
- [Oracle: Connecting to a Linux instance](https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/connect-to-linux-instance.htm)
- [Docker: Install Docker Engine using the CentOS RPM repository](https://docs.docker.com/engine/install/centos/)
- [Docker: Install the Compose plugin](https://docs.docker.com/compose/install/)
