#!/usr/bin/env bash
set -Eeuo pipefail

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$project_dir"

if [[ ! -f .env ]]; then
  echo "Missing .env. Copy .env.example to .env and add the rotated Discord token." >&2
  exit 2
fi

if grep -Eq '^DISCORD_TOKEN=(replace-|$)' .env; then
  echo "DISCORD_TOKEN is still empty or a placeholder." >&2
  exit 2
fi

mkdir -p data/backups
chmod 700 data data/backups
chmod 600 .env

export BOT_UID="$(id -u)"
export BOT_GID="$(id -g)"

docker compose config --quiet
docker compose build --pull
docker compose up -d --remove-orphans
docker compose ps
