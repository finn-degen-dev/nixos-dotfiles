#!/usr/bin/env bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Update System
# @raycast.mode silent

# Optional parameters:
# @raycast.packageName System
# @raycast.icon 󰚰

# Documentation:
# @raycast.description Offload package builds and flake updates to GitHub Actions and Cachix, then apply locally
# @raycast.author BoredVoidAter

set -euo pipefail
export PATH="/run/wrappers/bin:/run/current-system/sw/bin:/etc/profiles/per-user/$USER/bin:$PATH"

FROM_LAUNCHER=0
FORCE_FRESH=0
EXTRA_ARGS=()

while [ "$#" -gt 0 ]; do
  case "$1" in
    --from-launcher)
      FROM_LAUNCHER=1
      shift
      ;;
    --fresh)
      FORCE_FRESH=1
      shift
      ;;
    *)
      EXTRA_ARGS+=("$1")
      shift
      ;;
  esac
done

if [ ! -t 0 ] && command -v alacritty >/dev/null 2>&1; then
  REEXEC_ARGS=(--from-launcher)
  [ "$FORCE_FRESH" -eq 1 ] && REEXEC_ARGS+=(--fresh)
  if [ "${#EXTRA_ARGS[@]}" -gt 0 ]; then
    REEXEC_ARGS+=("${EXTRA_ARGS[@]}")
  fi
  exec alacritty --title "System Update" -e bash "$0" "${REEXEC_ARGS[@]}"
fi

if [ "$FROM_LAUNCHER" -eq 1 ]; then
  trap 'rc=$?; echo ""; read -rp "Finished (exit $rc). Press [Enter] to close..." _' EXIT
fi

DOTFILES_DIR="$HOME/nixos-dotfiles"
cd "$DOTFILES_DIR" || exit 1

notify() {
  local urgency="$1"
  local title="$2"
  local msg="$3"
  notify-send -u "$urgency" -i system-software-update "$title" "$msg" || true
}

notify "normal" "System Update" "Checking for updates..."

# 1. Pull upstream changes first to pick up scheduled CI-cached flake.lock updates
LOCK_BEFORE=$(sha256sum flake.lock 2>/dev/null | awk '{print $1}' || true)
PULLED_LOCK=0

if git rev-parse --abbrev-ref --symbolic-full-name '@{u}' >/dev/null 2>&1; then
  echo "==> Pulling latest changes from upstream..."
  git pull --rebase --autostash
fi

LOCK_AFTER=$(sha256sum flake.lock 2>/dev/null | awk '{print $1}' || true)
if [ -n "$LOCK_BEFORE" ] && [ "$LOCK_BEFORE" != "$LOCK_AFTER" ]; then
  PULLED_LOCK=1
fi

# 2. Update flake inputs unless a fresh CI-cached flake.lock was just pulled
NIX_BUILD_OPTS=()

if [ "$PULLED_LOCK" -eq 1 ] && [ "$FORCE_FRESH" -eq 0 ]; then
  echo "==> Pulled CI-updated flake.lock; skipping 'nix flake update' to maximize Cachix hits (pass --fresh to force)."
else
  echo "==> Updating flake inputs..."
  nix flake update

  echo "==> Inspecting update requirements..."
  DRY_RUN=$(nix build .#nixosConfigurations.nixos-btw.config.system.build.toplevel --dry-run 2>&1 || true)

  BUILD_COUNT=$(echo "$DRY_RUN" | awk '/derivations will be built:/ {print $2}' || true)
  BUILD_COUNT=${BUILD_COUNT:-0}

  # Only offload to GitHub Actions when heavy custom/unfree packages need rebuilding
  CUSTOM_BUILDS=$(echo "$DRY_RUN" | grep -E '\.drv$' | grep -E '/[a-z0-9]{32}-(nchat-[0-9]|concord-tui-|aseprite-|hplip-|ytm-player-)' || true)

  if [ -n "$CUSTOM_BUILDS" ]; then
    if ! gh auth status >/dev/null 2>&1; then
      notify "critical" "Update Failed" "GitHub CLI ('gh') is not logged in. Run 'gh auth login' in a terminal."
      exit 1
    fi

    if ! git diff --quiet -- ':!flake.lock' || ! git diff --cached --quiet -- ':!flake.lock'; then
      notify "critical" "Update Aborted" "Uncommitted local changes detected. Commit or stash before cloud build."
      echo "Error: Uncommitted changes outside flake.lock would desync the cloud build and rebase." >&2
      exit 1
    fi

    notify "normal" "System Update" "Heavy compilation needed ($BUILD_COUNT packages). Offloading to GitHub..."

    if ! git diff --quiet -- flake.lock; then
      git add flake.lock
      git commit -m "chore(flake): lockfile update"
    fi

    if ! git push origin HEAD; then
      notify "critical" "Update Failed" "Could not push flake.lock to origin. Resolve git state first."
      exit 1
    fi

    PREV_RUN_ID=$(gh run list --workflow=maintenance.yml --limit 1 --json databaseId -q '.[0].databaseId // ""')

    if ! gh workflow run maintenance.yml; then
      notify "critical" "Update Failed" "Could not trigger maintenance.yml on GitHub."
      exit 1
    fi

    RUN_ID=""
    for _ in $(seq 1 30); do
      sleep 2
      CANDIDATE=$(gh run list --workflow=maintenance.yml --limit 1 --json databaseId -q '.[0].databaseId // ""')
      if [ -n "$CANDIDATE" ] && [ "$CANDIDATE" != "$PREV_RUN_ID" ]; then
        RUN_ID="$CANDIDATE"
        break
      fi
    done

    if [ -z "$RUN_ID" ]; then
      notify "critical" "Update Failed" "Timed out waiting for GitHub Actions run to start."
      exit 1
    fi

    notify "normal" "System Update" "Cloud build running on GitHub"

    if ! gh run watch "$RUN_ID" --exit-status; then
      notify "critical" "Update Failed" "Cloud build failed! Check 'gh run view' for details."
      exit 1
    fi

    notify "normal" "System Update" "Cloud build passed! Fetching from Cachix..."
    # Bypass negative narinfo cache entries recorded during --dry-run
    NIX_BUILD_OPTS+=(--option narinfo-cache-negative-ttl 0)
  else
    echo "==> All heavy packages have pre-built binaries available. Skipping cloud build!"
  fi
fi

# 3. Single evaluation and parallel download into /nix/store
notify "normal" "System Update" "Building and downloading pre-built binaries..."
if ! TOPLEVEL=$(nix build .#nixosConfigurations.nixos-btw.config.system.build.toplevel \
  --no-link --print-out-paths \
  ${NIX_BUILD_OPTS[@]+"${NIX_BUILD_OPTS[@]}"}); then
  notify "critical" "Update Failed" "System build failed. Inspect terminal output for details."
  exit 1
fi

if [ -z "$TOPLEVEL" ] || [ ! -x "$TOPLEVEL/bin/switch-to-configuration" ]; then
  notify "critical" "Update Failed" "System build did not produce a valid toplevel closure."
  exit 1
fi

# 4. Activate pre-built closure directly (GC and store optimisation run via systemd timers)
notify "normal" "System Update" "Applying update..."
if ! sudo nix-env -p /nix/var/nix/profiles/system --set "$TOPLEVEL" || \
   ! sudo systemd-run --collect --no-ask-password --pipe --quiet --service-type=exec --wait \
       --unit="system-update-switch-$$" \
       "$TOPLEVEL/bin/switch-to-configuration" switch; then
  notify "critical" "Update Failed" "Local switch failed. Run 'nrs' to inspect errors."
  exit 1
fi

notify "normal" "System Update Complete" "System upgraded successfully! ✨"
