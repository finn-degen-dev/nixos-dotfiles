{ pkgs, ... }:

let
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
    baobab
    gdu
    dust
    duf
    nix-tree
    storage-clean
  ];
}
