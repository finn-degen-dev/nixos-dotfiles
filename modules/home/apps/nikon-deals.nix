{ pkgs, ... }:

let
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

      exec python3 "$SCRIPT" "$@"
    '';
  };

  nikon-deals-sweep = pkgs.writeShellApplication {
    name = "nikon-deals-sweep";
    runtimeInputs = [
      nikon-deals
      pkgs.gnused
      pkgs.libnotify
      pkgs.coreutils
    ];
    text = ''
      OUTPUT="$(nikon-deals "$@")"
      printf '%s\n' "$OUTPUT"

      NEW_COUNT="$(printf '%s\n' "$OUTPUT" | sed -nE 's/^## New Bargains & Price Drops \(([0-9]+)\)$/\1/p; T; q' || true)"
      if [[ "$NEW_COUNT" =~ ^[0-9]+$ ]] && [ "$NEW_COUNT" -gt 0 ]; then
        notify-send -i camera-photo "Nikon 1 Deals" "$NEW_COUNT new EU bargain(s) found — check ntfy or ~/.local/share/nikon-deals/latest-report.md" || true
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
