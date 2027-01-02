#!/usr/bin/env bash
# Executed automatically by the Galaxy S5 after `git pull`.
# Runs up to 2 stalest profiles per tick (parallelized across platforms inside engine.py)
# with a per-profile minimum interval and automatic rate-limit cooldowns in rate_limits.json.
set -u

DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENGINE="$DIR/engine.py"
WEB="$DIR/web.py"
STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/deal-hunter"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
mkdir -p "$STATE_DIR"

# Prevent overlapping S5 runner invocations if a sweep runs long
if command -v flock >/dev/null 2>&1; then
  exec 9>"$STATE_DIR/s5-runner.lock"
  if ! flock -n 9; then
    echo "[$(date '+%Y-%m-%d %H:%M:%S')] previous runner still active; skipping tick"
    exit 0
  fi
fi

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
MIN_GAP_SEC=360          # Don't re-sweep the same profile within 6 min
MAX_PER_TICK=2           # 2 profiles per ~5m tick => ~10-12m refresh for every profile
INTER_PROFILE_SLEEP=8    # Gentle breather between profiles

NOW_TS="$(date +%s)"

# Build list of (mtime, profile) so missing DBs (mtime=0) and stalest profiles always run first
CANDIDATES=()
for i in "${!PROFILES[@]}"; do
  p="${PROFILES[$i]}"
  d="${DATA_DIRS[$i]}"
  rep="$DATA_HOME/$d/latest-report.md"
  db="$DATA_HOME/$d/seen.db"
  if [ ! -f "$db" ]; then
    CANDIDATES+=("0:$p")
  elif [ -f "$rep" ]; then
    mt="$(stat -c %Y "$rep" 2>/dev/null || echo 0)"
    age=$((NOW_TS - mt))
    if [ "$age" -ge "$MIN_GAP_SEC" ]; then
      CANDIDATES+=("${mt}:$p")
    fi
  else
    CANDIDATES+=("1:$p")
  fi
done

if [ "${#CANDIDATES[@]}" -eq 0 ]; then
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] all profiles fresh (<${MIN_GAP_SEC}s); resting"
  exit 0
fi

mapfile -t ORDERED < <(printf '%s\n' "${CANDIDATES[@]}" | sort -t: -k1,1n | head -n "$MAX_PER_TICK")

RAN=0
for entry in "${ORDERED[@]}"; do
  PROFILE="${entry#*:}"
  if [ "$RAN" -gt 0 ]; then
    sleep "$INTER_PROFILE_SLEEP"
  fi
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] profile=$PROFILE"
  python3 "$ENGINE" "$PROFILE" --free-only --ai-bg
  RAN=$((RAN + 1))
done
