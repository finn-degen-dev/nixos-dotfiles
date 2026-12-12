{ pkgs, ... }:

let
  downloads-to-trash = pkgs.writeShellApplication {
    name = "downloads-to-trash";
    runtimeInputs = [
      pkgs.trash-cli
      pkgs.findutils
      pkgs.coreutils
    ];
    text = ''
      DOWNLOADS_DIR="$HOME/Downloads"
      STATE_DIR="''${XDG_STATE_HOME:-$HOME/.local/state}"
      BOOT_ID_FILE="$STATE_DIR/downloads-trashed-boot-id"

      if [ -r /proc/sys/kernel/random/boot_id ]; then
        CUR_BOOT_ID="$(cat /proc/sys/kernel/random/boot_id)"
        if [ -f "$BOOT_ID_FILE" ] && [ "$(cat "$BOOT_ID_FILE")" = "$CUR_BOOT_ID" ]; then
          exit 0
        fi
      else
        CUR_BOOT_ID=""
      fi

      if [ -d "$DOWNLOADS_DIR" ]; then
        find "$DOWNLOADS_DIR" -mindepth 1 -maxdepth 1 -exec trash-put -- {} +
      fi

      if [ -n "$CUR_BOOT_ID" ]; then
        mkdir -p "$STATE_DIR"
        printf '%s\n' "$CUR_BOOT_ID" > "$BOOT_ID_FILE"
      fi
    '';
  };

  trash-auto-empty = pkgs.writeShellApplication {
    name = "trash-auto-empty";
    runtimeInputs = [ pkgs.trash-cli ];
    text = ''
      TRASH_DIR="''${XDG_DATA_HOME:-$HOME/.local/share}/Trash"
      if [ -d "$TRASH_DIR" ]; then
        exec trash-empty --trash-dir "$TRASH_DIR" -f 7
      fi
    '';
  };

  storage-clean = pkgs.writeShellApplication {
    name = "storage-clean";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.duf
      pkgs.dust
      pkgs.findutils
      pkgs.gawk
      pkgs.trash-cli
    ];
    text = ''
      set -u

      ask() {
        local prompt="$1"
        local reply=""
        read -r -p "$prompt [y/N] " reply || return 1
        case "$reply" in
          [yY]|[yY][eE][sS]) return 0 ;;
          *) return 1 ;;
        esac
      }

      dir_size() {
        local target="$1"
        if [ -e "$target" ]; then
          du -sh "$target" 2>/dev/null | awk '{print $1}'
        else
          printf '0B\n'
        fi
      }

      clear_dir() {
        local target="$1"
        if [ -d "$target" ]; then
          find "$target" -mindepth 1 -delete 2>/dev/null || true
        fi
      }

      free_bytes() {
        df --output=avail -B1 / | tail -n 1 | tr -d '[:space:]'
      }

      BEFORE_FREE=$(free_bytes)

      echo "========================================="
      echo " Storage Overview"
      echo "========================================="
      duf -only local || df -h /
      echo ""

      TRASH_DIR="''${XDG_DATA_HOME:-$HOME/.local/share}/Trash"
      if [ -d "$TRASH_DIR/files" ] && [ -n "$(find "$TRASH_DIR/files" -mindepth 1 -maxdepth 1 2>/dev/null)" ]; then
        echo "Trash size: $(dir_size "$TRASH_DIR")"
        if ask "Empty Trash?"; then
          trash-empty -f || true
        fi
        echo ""
      fi

      THUMB_DIR="''${XDG_CACHE_HOME:-$HOME/.cache}/thumbnails"
      PIP_CACHE="''${XDG_CACHE_HOME:-$HOME/.cache}/pip"
      UV_CACHE="''${XDG_CACHE_HOME:-$HOME/.cache}/uv"
      echo "Safe cache sizes: thumbnails=$(dir_size "$THUMB_DIR"), uv=$(dir_size "$UV_CACHE"), pip=$(dir_size "$PIP_CACHE")"
      if ask "Clean thumbnails, uv, and pip caches?"; then
        clear_dir "$THUMB_DIR"
        clear_dir "$PIP_CACHE"
        if command -v uv >/dev/null 2>&1; then
          uv cache clean || true
        else
          clear_dir "$UV_CACHE"
        fi
      fi
      echo ""

      if command -v flatpak >/dev/null 2>&1; then
        if ask "Remove unused Flatpak runtimes?"; then
          flatpak uninstall --unused -y || true
        fi
        echo ""
      fi

      if ask "Collect Nix garbage older than 7 days (user + system) & optimise store?"; then
        nix-collect-garbage --delete-older-than 7d || true
        sudo nix-collect-garbage --delete-older-than 7d || true
        sudo nix-store --optimise || true
      fi
      echo ""

      if ask "Vacuum systemd journal logs older than 7 days?"; then
        sudo journalctl --vacuum-time=7d || true
      fi
      echo ""

      AFTER_FREE=$(free_bytes)
      RECLAIMED=$(( AFTER_FREE - BEFORE_FREE ))
      echo "========================================="
      if [ "$RECLAIMED" -gt 0 ]; then
        echo " Reclaimed on /: $(numfmt --to=iec-i --suffix=B "$RECLAIMED")"
      else
        echo " Cleanup finished."
      fi
      echo "========================================="
      duf -only local || df -h /
    '';
  };
in
{
  home.packages = with pkgs; [
    xfconf
    trash-cli
    baobab
    gdu
    dust
    duf
    nix-tree
    storage-clean
  ];

  xdg.configFile."Thunar/uca.xml" = {
    force = true;
    text = ''
      <?xml version="1.0" encoding="UTF-8"?>
      <actions>
        <action>
          <icon>localsend</icon>
          <name>Send via LocalSend</name>
          <command>localsend_app %F</command>
          <patterns>*</patterns>
          <directories/>
        </action>
      </actions>
    '';
  };

  # Move Downloads contents to Trash once per boot (boot_id guard prevents mid-session rebuild triggers)
  systemd.user.services.downloads-to-trash = {
    Unit = {
      Description = "Move files in Downloads to Trash on boot";
    };
    Service = {
      Type = "oneshot";
      RemainAfterExit = true;
      ExecStart = "${downloads-to-trash}/bin/downloads-to-trash";
    };
    Install = {
      WantedBy = [ "default.target" ];
    };
  };

  # Permanently delete items in Trash older than 7 days (using DeletionDate from .trashinfo)
  systemd.user.services.trash-auto-empty = {
    Unit = {
      Description = "Delete trashed files older than 7 days";
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${trash-auto-empty}/bin/trash-auto-empty";
    };
  };

  systemd.user.timers.trash-auto-empty = {
    Unit = {
      Description = "Schedule automatic Trash cleanup after 7 days";
    };
    Timer = {
      Unit = "trash-auto-empty.service";
      OnBootSec = "2min";
      OnUnitActiveSec = "24h";
      Persistent = true;
    };
    Install = {
      WantedBy = [ "timers.target" ];
    };
  };
}
