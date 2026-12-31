{ config, pkgs, ... }:

let
  pythonEnv = pkgs.python3.withPackages (ps: [
    ps.requests
    ps.feedparser
    ps.pandas
    ps.yt-dlp        # <-- provides Python's `import yt_dlp`
  ]);

  yt-radar-run = pkgs.writeShellApplication {
    name = "yt-radar-run";
    runtimeInputs = [
      pythonEnv
      config.boredvoidater.ntfy.sendPackage
      pkgs.findutils
      pkgs.gnused
      pkgs.libnotify
      pkgs.systemd
      pkgs.coreutils
    ];
    text = ''
      SCRIPT="$HOME/Projects/yt-radar/yt_radar_de.py"
      REPORTS_DIR="$HOME/Projects/yt-radar/reports"
      if [ ! -f "$SCRIPT" ]; then
        echo "Error: Could not find $SCRIPT" >&2
        exit 1
      fi

      echo "Running DACH YouTube Radar..."
      ${pythonEnv}/bin/python3 "$SCRIPT"

      SUMMARY="Morning brief ready in ~/Projects/yt-radar/reports/ & Gmail (aerc)"
      if [ -d "$REPORTS_DIR" ]; then
        LATEST_REPORT="$(find "$REPORTS_DIR" -maxdepth 2 -type f \( -name '*.md' -o -name '*.txt' \) -printf '%T@ %p\n' 2>/dev/null | sort -nr | head -n 1 | cut -d' ' -f2- || true)"
        if [ -n "$LATEST_REPORT" ] && [ -s "$LATEST_REPORT" ]; then
          PREVIEW="$(sed -e '/^[[:space:]]*$/d' "$LATEST_REPORT" | head -n 18 | head -c 1100 || true)"
          if [ -n "$PREVIEW" ]; then
            SUMMARY="$(printf 'Report: %s\n\n%s' "$(basename "$LATEST_REPORT")" "$PREVIEW")"
          fi
        fi
      fi

      NTFY_SENT=0
      if ntfy-send --title "DACH YT Radar" --tags "tv,chart_with_upwards_trend" "$SUMMARY"; then
        NTFY_SENT=1
      fi

      if [ "$NTFY_SENT" -eq 0 ] || ! systemctl --user is-active --quiet ntfy-listener.service 2>/dev/null; then
        notify-send -i video-x-generic "DACH YT Radar" "Morning brief ready in ~/Projects/yt-radar/reports/ & Gmail (aerc)" || true
      fi
    '';
  };
in
{
  home.packages = [ yt-radar-run ];

  systemd.user.services.yt-radar = {
    Unit = {
      Description = "Daily DACH YouTube Opportunity & Gap Radar";
      After = [ "network-online.target" ];
      Wants = [ "network-online.target" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${yt-radar-run}/bin/yt-radar-run";
      Nice = 19;
    };
  };

  systemd.user.timers.yt-radar = {
    Unit.Description = "Run DACH YouTube Radar every morning at 06:30";
    Timer = {
      OnCalendar = "*-*-* 06:30:00";
      Persistent = true;
      RandomizedDelaySec = "3min";
    };
    Install.WantedBy = [ "timers.target" ];
  };
}
