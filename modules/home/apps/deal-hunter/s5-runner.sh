#!/usr/bin/env bash
# Executed automatically by the Galaxy S5 every ~5 minutes after `git pull`.
# Edit this file and `git push` to change what the S5 hunts — no SSH needed.
set -u

TICK="${1:-0}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENGINE="$DIR/engine.py"
WEB="$DIR/web.py"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/deal-hunter"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
mkdir -p "$STATE_DIR"

# Keep tiny LAN dashboard alive on :8080 (auto-restarts whenever web.py changes in git)
if [ -f "$WEB" ]; then
  WEB_PID_FILE="$STATE_DIR/web.pid"
  WEB_HASH_FILE="$STATE_DIR/web.sha256"
  CUR_HASH="$(sha256sum "$WEB" | awk '{print $1}')"
  OLD_HASH="$(cat "$WEB_HASH_FILE" 2>/dev/null || true)"
  OLD_PID="$(cat "$WEB_PID_FILE" 2>/dev/null || true)"

  if [ -z "$OLD_PID" ] || ! kill -0 "$OLD_PID" 2>/dev/null || [ "$CUR_HASH" != "$OLD_HASH" ]; then
    [ -n "$OLD_PID" ] && kill "$OLD_PID" 2>/dev/null || true
    nohup python3 "$WEB" --port 8080 </dev/null >/dev/null 2>&1 &
    printf '%s\n' "$!" > "$WEB_PID_FILE"
    printf '%s\n' "$CUR_HASH" > "$WEB_HASH_FILE"
  fi
fi

PROFILES=(nikon parts controllers mice)
DATA_DIRS=(nikon-deals parts-deals controller-deals mouse-deals)

# Run any newly added profile first if its seen.db does not exist yet
PROFILE=""
for i in "${!PROFILES[@]}"; do
  if [ ! -f "$DATA_HOME/${DATA_DIRS[$i]}/seen.db" ]; then
    PROFILE="${PROFILES[$i]}"
    break
  fi
done

# Maintain our own tick counter so rotation works even if the outer caller wraps at 2
TICK_FILE="$STATE_DIR/tick"
LOCAL_TICK="$(cat "$TICK_FILE" 2>/dev/null || printf '%s' "$TICK")"
[[ "$LOCAL_TICK" =~ ^[0-9]+$ ]] || LOCAL_TICK=0

if [ -z "$PROFILE" ]; then
  PROFILE="${PROFILES[$((LOCAL_TICK % ${#PROFILES[@]}))]}"
fi
printf '%s\n' "$((LOCAL_TICK + 1))" > "$TICK_FILE"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] tick=$LOCAL_TICK profile=$PROFILE"

python3 "$ENGINE" "$PROFILE" --free-only --ai-bg
