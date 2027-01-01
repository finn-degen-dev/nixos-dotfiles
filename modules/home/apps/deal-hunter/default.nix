{ config, pkgs, ... }:

let
  ntfyEnvFile = config.boredvoidater.ntfy.envFile;

  pythonEnv = pkgs.python3.withPackages (ps: [
    ps.httpx
    ps.beautifulsoup4
  ]);

  dealHunterSrc = pkgs.runCommand "deal-hunter-src" { } ''
    mkdir -p $out/lib/deal-hunter/profiles
    cp ${./common.py} $out/lib/deal-hunter/common.py
    cp ${./engine.py} $out/lib/deal-hunter/engine.py
    cp ${./profiles/__init__.py} $out/lib/deal-hunter/profiles/__init__.py
    cp ${./profiles/nikon.py} $out/lib/deal-hunter/profiles/nikon.py
    cp ${./profiles/parts.py} $out/lib/deal-hunter/profiles/parts.py
    cp ${./profiles/sata_usb.py} $out/lib/deal-hunter/profiles/sata_usb.py
    cp ${./profiles/sd_card.py} $out/lib/deal-hunter/profiles/sd_card.py
  '';

  deal-hunter = pkgs.writeShellApplication {
    name = "deal-hunter";
    runtimeInputs = [
      pythonEnv
      pkgs.nodejs
      pkgs.coreutils
    ];
    text = ''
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

      exec python3 ${dealHunterSrc}/lib/deal-hunter/engine.py "$@"
    '';
  };

  deal-hunter-sweep = pkgs.writeShellApplication {
    name = "deal-hunter-sweep";
    runtimeInputs = [
      deal-hunter
      pkgs.gnugrep
      pkgs.gnused
      pkgs.libnotify
      pkgs.systemd
      pkgs.coreutils
    ];
    text = ''
      PROFILE="''${1:-}"
      if [ -z "$PROFILE" ]; then
        echo "Usage: deal-hunter-sweep <profile> [args...]" >&2
        exit 1
      fi
      shift

      OUTPUT="$(deal-hunter "$PROFILE" "$@")"
      printf '%s\n' "$OUTPUT"

      NEW_COUNT="$(printf '%s\n' "$OUTPUT" | sed -nE 's/^## New Bargains & Price Drops \(([0-9]+)\)$/\1/p; T; q' || true)"
      if [[ "$NEW_COUNT" =~ ^[0-9]+$ ]] && [ "$NEW_COUNT" -gt 0 ]; then
        # When ntfy-listener is active with a configured topic, it handles both the desktop popup and local archival.
        HAS_NTFY=0
        if [ -r "${ntfyEnvFile}" ] && grep -Eq '^NTFY_URL=.+' "${ntfyEnvFile}"; then
          HAS_NTFY=1
        fi
        if [ "$HAS_NTFY" -eq 0 ] || ! systemctl --user is-active --quiet ntfy-listener.service 2>/dev/null; then
          case "$PROFILE" in
            nikon)
              DATA_SUBDIR="nikon-deals"
              ICON="camera-photo"
              TITLE="Nikon 1 Deals"
              ;;
            parts)
              DATA_SUBDIR="parts-deals"
              ICON="computer"
              TITLE="Parts/Laptop Steals"
              ;;
            sd_card)
              DATA_SUBDIR="sd-card-deals"
              ICON="media-flash"
              TITLE="64GB SDXC Deals"
              ;;
            *)
              DATA_SUBDIR="''${PROFILE}-deals"
              ICON="dialog-information"
              TITLE="Deal Hunter ($PROFILE)"
              ;;
          esac
          DATA_DIR="''${XDG_DATA_HOME:-$HOME/.local/share}/$DATA_SUBDIR"
          mkdir -p "$DATA_DIR"
          {
            printf '## %s — %s: %s new bargain(s)\n\n' "$(date '+%Y-%m-%d %H:%M:%S')" "$TITLE" "$NEW_COUNT"
            printf '%s\n\n' "$OUTPUT"
          } >> "$DATA_DIR/notifications.md"
          notify-send -i "$ICON" "$TITLE" "$NEW_COUNT new bargain(s) found — saved to ~/.local/share/$DATA_SUBDIR/notifications.md" || true
        fi
      fi
    '';
  };

  nikon-deals = pkgs.writeShellScriptBin "nikon-deals" ''
    exec ${deal-hunter}/bin/deal-hunter nikon "$@"
  '';

  nikon-deals-sweep = pkgs.writeShellScriptBin "nikon-deals-sweep" ''
    exec ${deal-hunter-sweep}/bin/deal-hunter-sweep nikon "$@"
  '';

  parts-deals = pkgs.writeShellScriptBin "parts-deals" ''
    exec ${deal-hunter}/bin/deal-hunter parts "$@"
  '';

  parts-deals-sweep = pkgs.writeShellScriptBin "parts-deals-sweep" ''
    exec ${deal-hunter-sweep}/bin/deal-hunter-sweep parts "$@"
  '';

  sd-deals = pkgs.writeShellScriptBin "sd-deals" ''
    exec ${deal-hunter}/bin/deal-hunter sd_card "$@"
  '';

  sd-deals-sweep = pkgs.writeShellScriptBin "sd-deals-sweep" ''
    exec ${deal-hunter-sweep}/bin/deal-hunter-sweep sd_card "$@"
  '';
in
{
  home.packages = [
    deal-hunter
    deal-hunter-sweep
    nikon-deals
    nikon-deals-sweep
    parts-deals
    parts-deals-sweep
    sd-deals
    sd-deals-sweep
  ];

  systemd.user.services.nikon-deals-fast = {
    Unit = {
      Description = "Deal Hunter: Nikon 1 (Free EU Classifieds Sweep)";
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
    Unit.Description = "Run free EU Nikon 1 classifieds sweep every 10 minutes";
    Timer = {
      OnCalendar = "*-*-* *:00/10:00";
      Persistent = true;
      RandomizedDelaySec = "1min";
    };
    Install.WantedBy = [ "timers.target" ];
  };

  systemd.user.services.nikon-deals-full = {
    Unit = {
      Description = "Deal Hunter: Nikon 1 (Full Pan-EU Sweep)";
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

  systemd.user.services.parts-deals-fast = {
    Unit = {
      Description = "Deal Hunter: EU RAM (DDR4/DDR5/ECC), OEM/2230/PLP SSDs, 1L Mini PCs & Harvestable Laptops";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${parts-deals-sweep}/bin/parts-deals-sweep --free-only";
      Nice = 19;
    };
  };

  systemd.user.timers.parts-deals-fast = {
    Unit.Description = "Run EU RAM/SSD/Mini-PC/laptop parts sniper every 10 minutes";
    Timer = {
      OnCalendar = "*-*-* *:05/10:00";
      Persistent = true;
      RandomizedDelaySec = "1min";
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
