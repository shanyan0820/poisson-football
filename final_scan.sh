#!/usr/bin/env bash
set -euo pipefail
ROOT="/home/user/Doubao/chats/38418163557338370/poisson-football"
cd "$ROOT"
rc=0
python3 final_scan.py || rc=$?
if [ "$rc" = "3" ]; then exit 0; fi
if [ "$rc" != "0" ]; then exit "$rc"; fi
DATES=$(cat /tmp/final_scan_dates)
python3 fetch_yapan.py --dates "$DATES" --near-hours 1.5 --only-final
SKIP_FETCH=1 bash publish_site.sh
