{ config, pkgs, lib, ... }:

let
  chineseDir = "${config.home.homeDirectory}/Notes/chinese";

  pythonEnv = pkgs.python3.withPackages (ps:
    [
      ps.fastapi
      ps.uvicorn
      ps.pydantic
      ps.requests
    ]
    ++ lib.optionals (ps ? edge-tts) [ ps.edge-tts ]
    ++ lib.optionals (ps ? jieba) [ ps.jieba ]
    ++ lib.optionals (ps ? genanki) [ ps.genanki ]
  );

  appSrc = pkgs.runCommand "chinese365-src" { } ''
    mkdir -p $out/lib/chinese365
    cp ${./server.py} $out/lib/chinese365/server.py
    cp ${./index.html} $out/lib/chinese365/index.html
  '';

  # Keep the standard webapp extensions and site blocks, but allow YouTube for Chinese immersion
  chinese365ChromePolicy = builtins.toJSON {
    ExtensionInstallForcelist = [
      "ddkjiahejlhfcafbddmgiahcphecmpfh;https://clients2.google.com/service/update2/crx" # uBlock Origin Lite
      "hfjbmagddngcpeloejdejnfgbamkjaeg;https://clients2.google.com/service/update2/crx" # Vimium C
    ];
    URLBlocklist = [
      "reddit.com"
      "redd.it"
      "instagram.com"
      "tiktok.com"
      "x.com"
      "twitter.com"
      "twitch.tv"
    ];
    IncognitoModeAvailability = 1;
    BrowserGuestModeEnabled = false;
    BrowserAddPersonEnabled = false;
  };

  chromePolicyDir = pkgs.runCommand "chinese365-chrome-policy" { } ''
    mkdir -p $out
    cat > $out/policies.json <<'EOF'
${chinese365ChromePolicy}
EOF
  '';

  chinese365-server = pkgs.writeShellApplication {
    name = "chinese365-server";
    runtimeInputs = [
      pythonEnv
      pkgs.uv
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      export CHINESE365_DATA_DIR="${chineseDir}"
      export CHINESE365_STATIC_DIR="${appSrc}/lib/chinese365"
      export CHINESE365_GEMINI_KEYS_FILE="${config.sops.secrets."gemini_api_keys".path}"
      export CHINESE365_OMNIROUTE_ENV="${config.home.homeDirectory}/.config/omniroute/sops.env"
      export CHINESE365_HOST="127.0.0.1"
      export CHINESE365_PORT="8770"
      mkdir -p "$CHINESE365_DATA_DIR"
      exec uvicorn server:app \
        --app-dir "${appSrc}/lib/chinese365" \
        --host "$CHINESE365_HOST" \
        --port "$CHINESE365_PORT"
    '';
  };

  chinese365-app = pkgs.writeShellApplication {
    name = "chinese365-app";
    runtimeInputs = [
      chinese365-server
      pkgs.bubblewrap
      pkgs.curl
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      URL="http://127.0.0.1:8770"
      DATA_DIR="$HOME/.local/share/webapps/chinese365"
      LOG_FILE="''${XDG_RUNTIME_DIR:-/tmp}/chinese365.log"
      SERVER_PID=""

      cleanup() {
        if [ -n "$SERVER_PID" ] && kill -0 "$SERVER_PID" 2>/dev/null; then
          kill "$SERVER_PID" 2>/dev/null || true
        fi
      }
      trap cleanup EXIT INT TERM

      if ! curl -fsS -o /dev/null "$URL/api/health" 2>/dev/null; then
        chinese365-server >"$LOG_FILE" 2>&1 &
        SERVER_PID=$!
        for _ in $(seq 1 50); do
          if curl -fsS -o /dev/null "$URL/api/health" 2>/dev/null; then
            break
          fi
          if ! kill -0 "$SERVER_PID" 2>/dev/null; then
            echo "chinese365-server failed to start. Check $LOG_FILE" >&2
            exit 1
          fi
          sleep 0.1
        done
      fi

      mkdir -p "$DATA_DIR"

      BWRAP_ARGS=(--die-with-parent --dev-bind / /)
      if [ -d /etc/opt/chrome/policies/managed ]; then
        BWRAP_ARGS+=(--ro-bind "${chromePolicyDir}" /etc/opt/chrome/policies/managed)
      fi
      if [ -d /etc/chromium/policies/managed ]; then
        BWRAP_ARGS+=(--ro-bind "${chromePolicyDir}" /etc/chromium/policies/managed)
      fi

      bwrap "''${BWRAP_ARGS[@]}" \
        ${pkgs.google-chrome}/bin/google-chrome-stable \
        --app="$URL" \
        --user-data-dir="$DATA_DIR" \
        --class="chinese365" \
        --ozone-platform-hint=auto \
        --enable-wayland-ime \
        --no-first-run \
        --no-default-browser-check \
        "$@"
    '';
  };
in
{
  home.packages = [
    chinese365-server
    chinese365-app
  ];

  xdg.desktopEntries.chinese365 = {
    name = "Chinese 365";
    genericName = "Mandarin Immersion & Anki Reader";
    comment = "365-day i+1 Chinese reader with AnkiConnect leech recovery and Gemini API";
    exec = "chinese365-app";
    icon = "accessories-dictionary";
    terminal = false;
    categories = [ "Education" "Languages" "Utility" ];
    settings = {
      StartupWMClass = "chinese365";
    };
  };
}
