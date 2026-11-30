#!/usr/bin/env bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Storage Analyzer & Cleanup
# @raycast.mode silent

# Optional parameters:
# @raycast.packageName System
# @raycast.icon 󰋊

# Documentation:
# @raycast.description Analyze disk usage (Baobab, gdu, nix-tree) and clean Nix store, caches, Flatpaks, and Trash
# @raycast.author BoredVoidAter

export PATH="/run/current-system/sw/bin:/etc/profiles/per-user/$USER/bin:$PATH"

OPT_CLEAN="󰃢  Interactive Cleanup (Nix, Trash, Flatpak, Caches)"
OPT_GDU_HOME="󰋊  Analyze Home Directory (gdu)"
OPT_GDU_ROOT="󰆼  Analyze Root Filesystem (gdu)"
OPT_BAOBAB="󰄨  Disk Usage Analyzer GUI (Baobab)"
OPT_NIX_TREE="󱄅  Inspect Nix System Closure (nix-tree)"

CHOICE=$(printf "%s\n%s\n%s\n%s\n%s\n" \
  "$OPT_CLEAN" \
  "$OPT_GDU_HOME" \
  "$OPT_GDU_ROOT" \
  "$OPT_BAOBAB" \
  "$OPT_NIX_TREE" |
  vicinae dmenu --placeholder "Storage Analyzer & Cleanup")

[ -z "$CHOICE" ] && exit 0

case "$CHOICE" in
*"Interactive Cleanup"*)
  exec alacritty --title "Storage Cleanup" -e bash -c 'storage-clean; echo ""; read -rp "Press [Enter] to close..." _'
  ;;
*"Home Directory"*)
  exec alacritty --title "gdu (~)" -e gdu "$HOME"
  ;;
*"Root Filesystem"*)
  exec alacritty --title "gdu (/)" -e gdu /
  ;;
*"Baobab"*)
  nohup baobab >/dev/null 2>&1 &
  ;;
*"nix-tree"*)
  exec alacritty --title "nix-tree" -e nix-tree /run/current-system
  ;;
esac
