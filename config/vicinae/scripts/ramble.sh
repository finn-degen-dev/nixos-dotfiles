#!/usr/bin/env bash

# Required parameters:
# @raycast.schemaVersion 1
# @raycast.title Voice Ramble (Dictate Note)
# @raycast.mode silent

# Optional parameters:
# @raycast.packageName Notes
# @raycast.icon 󰍬

# Documentation:
# @raycast.description Record voice note, transcribe locally via whisper.cpp, copy to clipboard, and open in Neovim
# @raycast.author BoredVoidAter

export PATH="/run/current-system/sw/bin:/etc/profiles/per-user/$USER/bin:$PATH"

exec alacritty --class ramble --title "Voice Ramble" -e ramble
