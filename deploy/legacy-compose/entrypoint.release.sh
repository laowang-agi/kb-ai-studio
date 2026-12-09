#!/usr/bin/env bash
set -euo pipefail

seed_root="/app/seed-data"
data_root="${APP_DATA_DIR:-/app/backend/data}"

if [ -d "${seed_root}/media" ]; then
  while IFS= read -r -d '' seed_file; do
    relative_path="${seed_file#${seed_root}/}"
    target_file="${data_root}/${relative_path}"
    if [ ! -e "${target_file}" ]; then
      mkdir -p "$(dirname "${target_file}")"
      cp -a "${seed_file}" "${target_file}"
    fi
  done < <(find "${seed_root}/media" -type f -print0)
fi

exec "$@"
