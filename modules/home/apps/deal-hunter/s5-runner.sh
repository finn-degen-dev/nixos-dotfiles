#!/usr/bin/env bash
# Executed automatically by the Galaxy S5 every ~5 minutes after `git pull`.
# Edit this file and `git push` to change what the S5 hunts — no SSH needed.
set -u

TICK="${1:-0}"
DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ENGINE="$DIR/engine.py"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] tick=$TICK"

if [ $((TICK % 2)) -eq 0 ]; then
  python3 "$ENGINE" nikon --free-only
else
  python3 "$ENGINE" parts --free-only
fi

# Optional: run daily full sweep (eBay/Subito/Leboncoin) around 08:30 if API keys are in ~/.config/deal-hunter.env
ENV_FILE="${XDG_CONFIG_HOME:-$HOME/.config}/deal-hunter.env"
STAMP_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/deal-hunter"
TODAY="$(date '+%Y-%m-%d')"
HOUR="$(date '+%H')"
if [ "$HOUR" = "08" ] && [ -r "$ENV_FILE" ] && grep -Eq '^(SERPAPI_API_KEY|APIFY_TOKEN)=.+' "$ENV_FILE"; then
  if [ ! -f "$STAMP_DIR/nikon-full.date" ] || [ "$(cat "$STAMP_DIR/nikon-full.date" 2>/dev/null)" != "$TODAY" ]; then
    mkdir -p "$STAMP_DIR"
    printf '%s\n' "$TODAY" > "$STAMP_DIR/nikon-full.date"
    python3 "$ENGINE" nikon --ebay-mode compact
  fi
fi
