{ config, pkgs, ... }:

let
  employmentDir = "${config.home.homeDirectory}/Employment";

  pythonEnv = pkgs.python3.withPackages (ps: with ps; [
    fastapi
    uvicorn
    pydantic
    python-multipart
  ]);

  employment-server = pkgs.writeShellApplication {
    name = "employment-server";
    runtimeInputs = [ pythonEnv ];
    text = ''
      export EMPLOYMENT_DIR="${employmentDir}"
      export TRACKER_HOST="127.0.0.1"
      export TRACKER_PORT="8765"
      exec uvicorn main:app \
        --app-dir "${employmentDir}/app" \
        --host "$TRACKER_HOST" \
        --port "$TRACKER_PORT"
    '';
  };

  employment-mail-sync = pkgs.writeShellApplication {
    name = "employment-mail-sync";
    runtimeInputs = [ pythonEnv ];
    text = ''
      PW_FILE="${config.sops.secrets."employment_gmail_app_password".path}"
      if [ ! -s "$PW_FILE" ]; then
        echo "No sops secret employment_gmail_app_password found yet; skipping sync."
        exit 0
      fi
      export TRACKER_IMAP_HOST="imap.gmail.com"
      export TRACKER_IMAP_USER="finn.degen.dev@gmail.com"
      export TRACKER_IMAP_PASS_FILE="$PW_FILE"
      export TRACKER_API_URL="http://127.0.0.1:8765/api/ingest-email"
      exec python3 "${employmentDir}/app/mail_sync.py"
    '';
  };

  employment-app = pkgs.writeShellApplication {
    name = "employment-app";
    runtimeInputs = [
      employment-server
      pkgs.curl
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      URL="http://127.0.0.1:8765"
      DATA_DIR="$HOME/.local/share/webapps/employment"
      LOG_FILE="''${XDG_RUNTIME_DIR:-/tmp}/employment-tracker.log"
      SERVER_PID=""

      cleanup() {
        if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
          kill "$SERVER_PID" 2>/dev/null || true
        fi
      }
      trap cleanup EXIT INT TERM

      if ! curl -fsS -o /dev/null "$URL" 2>/dev/null; then
        employment-server >"$LOG_FILE" 2>&1 &
        SERVER_PID=$!
        for _ in $(seq 1 50); do
          if curl -fsS -o /dev/null "$URL" 2>/dev/null; then
            break
          fi
          sleep 0.1
        done
      fi

      mkdir -p "$DATA_DIR"
      ${pkgs.google-chrome}/bin/google-chrome-stable \
        --app="$URL" \
        --user-data-dir="$DATA_DIR" \
        --class="employment" \
        --ozone-platform-hint=auto \
        --no-first-run \
        --no-default-browser-check \
        "$@"
    '';
  };
in
{
  home.packages = [
    employment-server
    employment-mail-sync
    employment-app
  ];

  sops.secrets."employment_gmail_app_password" = {
    path = "${config.home.homeDirectory}/.config/employment-tracker/.gmail-app-password";
  };

  # Background server so mail-sync & Chrome webapp work instantly
  systemd.user.services.employment-tracker = {
    Unit = {
      Description = "Finn Duales Studium 2027 Tracker Web Server";
      After = [ "network.target" ];
    };
    Service = {
      ExecStart = "${employment-server}/bin/employment-server";
      Restart = "on-failure";
      RestartSec = 5;
    };
    Install = {
      WantedBy = [ "default.target" ];
    };
  };

  # Poll finn.degen.dev@gmail.com every 15 minutes
  systemd.user.services.employment-mail-sync = {
    Unit = {
      Description = "Sync recruiting emails from finn.degen.dev@gmail.com to Employment Tracker";
      After = [ "network-online.target" "employment-tracker.service" ];
      Wants = [ "network-online.target" "employment-tracker.service" ];
    };
    Service = {
      Type = "oneshot";
      ExecStart = "${employment-mail-sync}/bin/employment-mail-sync";
      Nice = 19;
    };
  };

  systemd.user.timers.employment-mail-sync = {
    Unit.Description = "Poll finn.degen.dev@gmail.com every 15 minutes";
    Timer = {
      OnBootSec = "2min";
      OnUnitActiveSec = "15min";
      Persistent = true;
    };
    Install.WantedBy = [ "timers.target" ];
  };

  xdg.desktopEntries.employment = {
    name = "Employment Tracker";
    genericName = "Duales Studium 2027 Command Center";
    comment = "Application tracker, Sankey funnel, and offer comparator";
    exec = "employment-app";
    icon = "applications-office";
    terminal = false;
    categories = [ "Office" "Utility" ];
    settings = {
      StartupWMClass = "employment";
    };
  };
}
