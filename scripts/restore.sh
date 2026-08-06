#!/usr/bin/env bash
set -Eeuo pipefail

if [[ $# -ne 1 ]]; then
  echo "Usage: $0 data/backups/community-helper-TIMESTAMP.db" >&2
  exit 2
fi

project_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
backup_path="$1"
cd "$project_dir"

if [[ "$backup_path" != data/backups/*.db || ! -f "$backup_path" ]]; then
  echo "Backup must be an existing .db file inside data/backups/." >&2
  exit 2
fi

docker compose stop bot
docker compose run --rm --no-deps bot \
  python -m community_helper.maintenance restore "/app/$backup_path" /app/data/library.db --confirm
docker compose up -d bot
