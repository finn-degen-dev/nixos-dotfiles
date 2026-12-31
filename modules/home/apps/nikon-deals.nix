{ config, pkgs, ... }:

let
  ntfyEnvFile = config.boredvoidater.ntfy.envFile;

  pythonEnv = pkgs.python3.withPackages (ps: [
    ps.httpx
    ps.beautifulsoup4
  ]);

  nikon-deals = pkgs.writeShellApplication {
    name = "nikon-deals";
    runtimeInputs = [
      pythonEnv
      pkgs.nodejs
      pkgs.coreutils
    ];
    text = ''
      SCRIPT="$HOME/Projects/nikon-deals/hunt.py"
      if [ ! -f "$SCRIPT" ]; then
        echo "Error: Could not find $SCRIPT" >&2
        exit 1
      fi

      if [ -r "${ntfyEnvFile}" ]; then
        while IFS='=' read -r k v || [ -n "$k" ]; do
          k="''${k%$'\r'}"
          v="''${v%$'\r'}"
          [[ -z "$k" || "$k" == \#* ]] && continue
          v="''${v#\"}"
          v="''${v%\"}"
          v="''${v#\'}"
          v="''${v%\'}"
          case "$k" in
            NTFY_URL)
              if [ -z "''${NTFY_URL:-}" ] && [ -n "$v" ]; then
                if [[ "$v" != http://* && "$v" != https://* ]]; then
                  v="https://ntfy.sh/''${v#/}"
                fi
                export NTFY_URL="''${v%/}"
              fi
              ;;
            NTFY_TOKEN)
              if [ -z "''${NTFY_TOKEN:-}" ] && [ -n "$v" ]; then
                export NTFY_TOKEN="$v"
              fi
              ;;
          esac
        done < "${ntfyEnvFile}"
      fi

      exec python3 "$SCRIPT" "$@"
    '';
  };

  nikon-deals-sweep = pkgs.writeShellApplication {
    name = "nikon-deals-sweep";
    runtimeInputs = [
      nikon-deals
      pkgs.gnused
      pkgs.libnotify
      pkgs.systemd
      pkgs.coreutils
    ];
    text = ''
      OUTPUT="$(nikon-deals "$@")"
      printf '%s\n' "$OUTPUT"

      NEW_COUNT="$(printf '%s\n' "$OUTPUT" | sed -nE 's/^## New Bargains & Price Drops \(([0-9]+)\)$/\1/p; T; q' || true)"
      if [[ "$NEW_COUNT" =~ ^[0-9]+$ ]] && [ "$NEW_COUNT" -gt 0 ]; then
        # When ntfy-listener is active with a configured topic, it handles both the desktop popup and local archival.
        HAS_NTFY=0
        if [ -r "${ntfyEnvFile}" ] && grep -Eq '^NTFY_URL=.+' "${ntfyEnvFile}"; then
          HAS_NTFY=1
        fi
        if [ "$HAS_NTFY" -eq 0 ] || ! systemctl --user is-active --quiet ntfy-listener.service 2>/dev/null; then
          DATA_DIR="''${XDG_DATA_HOME:-$HOME/.local/share}/nikon-deals"
          mkdir -p "$DATA_DIR"
          {
            printf '## %s — Nikon 1 Deals: %s new EU bargain(s)\n\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$NEW_COUNT"
            printf '%s\n\n' "$OUTPUT"
          } >> "$DATA_DIR/notifications.md"
          notify-send -i camera-photo "Nikon 1 Deals" "$NEW_COUNT new EU bargain(s) found — saved to ~/.local/share/nikon-deals/notifications.md" || true
        fi
      fi
    '';
  };
in
{
  home.packages = [
    nikon-deals
    nikon-deals-sweep
  ];

  systemd.user.services.nikon-deals-fast = {
    Unit = {
      Description = "Nikon 1 Deal Hunter (Free EU Classifieds Sweep)";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${nikon-deals-sweep}/bin/nikon-deals-sweep --free-only";
      Nice = 19;
    };
  };

  systemd.user.timers.nikon-deals-fast = {
    Unit.Description = "Run free EU Nikon 1 classifieds sweep every 15 minutes";
    Timer = {
      OnCalendar = "*-*-* *:00/15:00";
      Persistent = true;
      RandomizedDelaySec = "1min";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.nikon-deals-full = {
    Unit = {
      Description = "Nikon 1 Deal Hunter (Full Pan-EU Sweep)";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${nikon-deals-sweep}/bin/nikon-deals-sweep --ebay-mode compact";
      Nice = 19;
    };
  };

  systemd.user.timers.nikon-deals-full = {
    Unit.Description = "Run full pan-EU Nikon 1 deal sweep once daily at 08:30";
    Timer = {
      OnCalendar = "*-*-* 08:30:00";
      Persistent = true;
      RandomizedDelaySec = "5min";
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
