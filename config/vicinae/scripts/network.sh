#!/usr/bin/env bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Network & Wi-Fi Manager
# @raycast.mode silent

# Optional parameters:
# @raycast.packageName System
# @raycast.icon 󰤨

# Documentation:
# @raycast.description Connect to Wi-Fi, open captive portal login, manage LAN & saved NetworkManager profiles
# @raycast.author BoredVoidAter

export PATH="/run/current-system/sw/bin:/etc/profiles/per-user/$USER/bin:$PATH"

exec python3 "$HOME/.config/waybar/scripts/network.py" --menu
