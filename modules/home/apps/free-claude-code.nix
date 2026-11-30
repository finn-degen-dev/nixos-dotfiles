{ pkgs, config, ... }:

let
  pythonWithDeps = pkgs.python3.withPackages (ps: [ ps.beautifulsoup4 ]);

  mcp-de-deals = pkgs.writeShellApplication {
    name = "mcp-de-deals";
    runtimeInputs = [ pkgs.curl pythonWithDeps ];
    text = ''
      exec python3 ${./deals-mcp/server.py} "$@"
    '';
  };

  claude-free = pkgs.writeShellScriptBin "claude-free" ''
    set -u

    CLAUDE_FREE_DIR="$HOME/.local/share/free-claude-code"
    PID_FILE="$CLAUDE_FREE_DIR/fcc-server.pid"
    LOG_FILE="$CLAUDE_FREE_DIR/proxy.log"
    mkdir -p "$CLAUDE_FREE_DIR"

    export UV_INSTALL_DIR="$CLAUDE_FREE_DIR/.uv"
    export UV_TOOL_DIR="$CLAUDE_FREE_DIR/.uv-tools"
    export UV_TOOL_BIN_DIR="$CLAUDE_FREE_DIR/.uv-bin"
    UV_BIN="$UV_INSTALL_DIR/uv"

    export NPM_CONFIG_PREFIX="$CLAUDE_FREE_DIR/.npm-global"
    export PATH="$NPM_CONFIG_PREFIX/bin:$UV_TOOL_BIN_DIR:$PATH"

    FCC_PORT="$(${pkgs.gnugrep}/bin/grep -E '^PORT=' "$HOME/.fcc/.env" 2>/dev/null | tail -n1 | cut -d= -f2- | tr -d '"\r ' || true)"
    FCC_PORT="''${FCC_PORT:-8082}"
    HEALTH_URL="http://127.0.0.1:$FCC_PORT/health"

    # Fail stalled API calls instead of hanging indefinitely
    export API_TIMEOUT_MS="''${API_TIMEOUT_MS:-120000}"

    server_pids() {
      {
        [ -s "$PID_FILE" ] && cat "$PID_FILE"
        ${pkgs.procps}/bin/pgrep -f "$UV_TOOL_BIN_DIR/fcc-server" || true
      } | ${pkgs.gawk}/bin/awk 'NF && $1 ~ /^[0-9]+$/ && !seen[$1]++'
    }

    server_healthy() {
      ${pkgs.curl}/bin/curl -fsS --max-time 2 --noproxy '*' "$HEALTH_URL" >/dev/null 2>&1
    }

    stop_server() {
      local pids pid
      pids="$(server_pids)"
      if [ -n "$pids" ]; then
        for pid in $pids; do
          kill -TERM "$pid" 2>/dev/null || true
        done
        for _ in $(seq 1 20); do
          local alive=0
          for pid in $pids; do
            if kill -0 "$pid" 2>/dev/null; then
              alive=1
              break
            fi
          done
          [ "$alive" -eq 0 ] && break
          sleep 0.1
        done
        for pid in $pids; do
          kill -KILL "$pid" 2>/dev/null || true
        done
      fi
      rm -f "$PID_FILE"
    }

    ensure_installed() {
      if [ -d "$CLAUDE_FREE_DIR/.git" ]; then
        echo "Migrating from old git-based installation to uv package..."
        rm -rf "$CLAUDE_FREE_DIR"/* "$CLAUDE_FREE_DIR"/.* 2>/dev/null || true
        mkdir -p "$CLAUDE_FREE_DIR"
      fi

      if [ ! -x "$UV_BIN" ]; then
        echo "Installing standalone uv..."
        ${pkgs.curl}/bin/curl -LsSf --max-time 30 https://astral.sh/uv/install.sh \
          | env INSTALLER_NO_MODIFY_PATH=1 UV_INSTALL_DIR="$UV_INSTALL_DIR" sh
      fi

      if [ ! -x "$UV_TOOL_BIN_DIR/fcc-server" ] || [ ! -x "$UV_TOOL_BIN_DIR/fcc-claude" ]; then
        echo "Installing free-claude-code..."
        "$UV_BIN" tool install free-claude-code --quiet
      fi

      if ! command -v claude >/dev/null 2>&1; then
        echo "Installing official Claude Code CLI..."
        ${pkgs.nodejs}/bin/npm install -g @anthropic-ai/claude-code --quiet
      fi
    }

    case "''${1:-}" in
      --fcc-stop)
        stop_server
        echo "Stopped fcc-server."
        exit 0
        ;;
      --fcc-logs)
        exec tail -n 100 -f "$LOG_FILE"
        ;;
      --fcc-update)
        ensure_installed
        stop_server
        echo "Updating uv, free-claude-code, and Claude Code..."
        "$UV_BIN" self update 2>/dev/null || true
        "$UV_BIN" tool upgrade free-claude-code || "$UV_BIN" tool install --force free-claude-code
        ${pkgs.nodejs}/bin/npm install -g @anthropic-ai/claude-code@latest
        exit 0
        ;;
      --fcc-restart)
        shift
        stop_server
        ;;
    esac

    ensure_installed

    ${pkgs.python3}/bin/python3 -c '
import json, os
path = os.path.expanduser("~/.claude.json")
data = {}
if os.path.exists(path):
    try:
        with open(path, "r") as f:
            data = json.load(f)
    except Exception:
        data = {}
if not isinstance(data, dict):
    data = {}
servers = data.setdefault("mcpServers", {})
desired = {
    "type": "stdio",
    "command": "mcp-de-deals",
    "args": []
}
if servers.get("de-deals") != desired:
    servers["de-deals"] = desired
    with open(path, "w") as f:
        json.dump(data, f, indent=2)
'

    # Replace any lingering proxy process that fails /health instead of reusing a deadlocked instance
    if server_healthy; then
      echo "fcc-server is healthy on port $FCC_PORT. Connecting..."
    else
      if [ -n "$(server_pids)" ]; then
        echo "Found unresponsive fcc-server; restarting it..."
        stop_server
      fi

      echo "Starting fcc-server proxy..."
      "$UV_TOOL_BIN_DIR/fcc-server" > "$LOG_FILE" 2>&1 &
      SERVER_PID=$!
      printf '%s\n' "$SERVER_PID" > "$PID_FILE"

      READY=0
      for _ in $(seq 1 30); do
        if server_healthy; then
          READY=1
          break
        fi
        if ! kill -0 "$SERVER_PID" 2>/dev/null; then
          echo "Error: fcc-server crashed! Last lines of $LOG_FILE:" >&2
          tail -n 40 "$LOG_FILE" >&2 || true
          rm -f "$PID_FILE"
          exit 1
        fi
        sleep 0.5
      done

      if [ "$READY" -ne 1 ]; then
        echo "Error: fcc-server did not become healthy within 15s. Last lines of $LOG_FILE:" >&2
        tail -n 40 "$LOG_FILE" >&2 || true
        stop_server
        exit 1
      fi
    fi

    if [ ! -f "$CLAUDE_FREE_DIR/.configured" ] && [ ! -e "$HOME/.fcc/.env" ]; then
      echo "--------------------------------------------------------"
      echo "Opening the local Admin UI in your browser..."
      echo "Please configure your API keys (e.g. OpenRouter, etc.)."
      echo "--------------------------------------------------------"
      ${pkgs.xdg-utils}/bin/xdg-open "http://127.0.0.1:$FCC_PORT/admin" || true
      read -r -p "Once you click 'Apply' in the browser, press [Enter] here to launch Claude Code..."
      touch "$CLAUDE_FREE_DIR/.configured"
    fi

    cleanup() {
      if ! ${pkgs.procps}/bin/pgrep -f "$UV_TOOL_BIN_DIR/fcc-claude" >/dev/null 2>&1; then
        stop_server
      fi
    }
    trap cleanup EXIT INT TERM

    echo "Launching Claude Code via fcc-claude..."
    "$UV_TOOL_BIN_DIR/fcc-claude" "$@"
  '';
in
{
  home.packages = [
    claude-free
    mcp-de-deals
    pkgs.nodejs
    pkgs.xdg-utils
    pkgs.gnugrep
    pkgs.gawk
    pkgs.procps
    pkgs.curl
  ];

  home.sessionPath = [
    "${config.home.homeDirectory}/.local/share/free-claude-code/.npm-global/bin"
  ];

  sops.secrets."fcc_env" = {
    path = "${config.home.homeDirectory}/.fcc/.env";
  };
}
