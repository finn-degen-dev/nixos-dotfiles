{ pkgs, config, lib, ... }:

let
  sopsEnvPath = "${config.home.homeDirectory}/.config/omniroute/sops.env";

  omnirouteCommon = ''
    set -u

    OMNIROUTE_DIR="$HOME/.local/share/omniroute"
    NPM_GLOBAL="$OMNIROUTE_DIR/.npm-global"
    PID_FILE="$OMNIROUTE_DIR/omniroute.pid"
    LOG_FILE="$OMNIROUTE_DIR/omniroute.log"
    export DATA_DIR="$HOME/.omniroute"
    mkdir -p "$OMNIROUTE_DIR" "$DATA_DIR" "$HOME/.config/omniroute"

    export NPM_CONFIG_PREFIX="$NPM_GLOBAL"
    export PATH="$NPM_GLOBAL/bin:${lib.makeBinPath [ pkgs.nodejs pkgs.python3 pkgs.gcc pkgs.gnumake pkgs.curl pkgs.procps pkgs.gawk pkgs.coreutils ]}:$PATH"

    OMNIROUTE_PORT="''${OMNIROUTE_PORT:-20128}"
    OMNIROUTE_URL="http://127.0.0.1:$OMNIROUTE_PORT"
    HEALTH_URL="$OMNIROUTE_URL/api/health"

    # Fail stalled API calls instead of hanging indefinitely
    export API_TIMEOUT_MS="''${API_TIMEOUT_MS:-120000}"

    server_pids() {
      {
        [ -s "$PID_FILE" ] && cat "$PID_FILE"
        ${pkgs.procps}/bin/pgrep -f "$NPM_GLOBAL/bin/omniroute" || true
      } | ${pkgs.gawk}/bin/awk 'NF && $1 ~ /^[0-9]+$/ && !seen[$1]++'
    }

    server_healthy() {
      local code
      code="$(${pkgs.curl}/bin/curl -sS -o /dev/null -w '%{http_code}' --max-time 2 --noproxy '*' "$HEALTH_URL" 2>/dev/null || true)"
      case "$code" in
        200|401|403) return 0 ;;
        *) return 1 ;;
      esac
    }

    has_combo() {
      local target="$1"
      ${pkgs.python3}/bin/python3 -c '
import json, subprocess, sys
target = sys.argv[1]
for cmd in (["omniroute", "combo", "list", "--json"], ["omniroute", "combos", "list", "--json"], ["omniroute", "combo", "list"]):
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out = res.stdout or ""
    if res.returncode != 0:
        continue
    idx_obj = out.find("{")
    idx_arr = out.find("[")
    starts = [i for i in (idx_obj, idx_arr) if i != -1]
    if starts:
        try:
            data = json.JSONDecoder().raw_decode(out[min(starts):])[0]
            items = data if isinstance(data, list) else (data.get("combos") or data.get("data") or data.get("items") or [])
            if any(isinstance(c, dict) and c.get("name") == target and c.get("models") for c in items):
                sys.exit(0)
        except Exception:
            pass
    if target in out:
        sys.exit(0)
sys.exit(1)
' "$target"
    }

    combo_needs_refresh() {
      local target="$1"
      ${pkgs.python3}/bin/python3 -c '
import json, subprocess, sys
target = sys.argv[1]
for cmd in (["omniroute", "combo", "list", "--json"], ["omniroute", "combos", "list", "--json"]):
    res = subprocess.run(cmd, capture_output=True, text=True, check=False)
    out = res.stdout or ""
    if res.returncode != 0:
        continue
    idx_obj = out.find("{")
    idx_arr = out.find("[")
    starts = [i for i in (idx_obj, idx_arr) if i != -1]
    if not starts:
        continue
    try:
        data = json.JSONDecoder().raw_decode(out[min(starts):])[0]
        items = data if isinstance(data, list) else (data.get("combos") or data.get("data") or data.get("items") or [])
        for c in items:
            if not isinstance(c, dict) or c.get("name") != target:
                continue
            models = c.get("models") or []
            if not models:
                sys.exit(0)
            model_ids = [
                (m.get("model") if isinstance(m, dict) else str(m))
                for m in models
            ]
            has_gemini = any(mid.startswith(("gemini/", "google/")) for mid in model_ids)
            has_stale = any(("nemotron-3-ultra" in mid or "gemini-3.1-pro" in mid) for mid in model_ids)
            if has_gemini and not has_stale:
                sys.exit(1)
            sys.exit(0)
        sys.exit(0)
    except Exception:
        pass
sys.exit(0)
' "$target"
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
      if [ ! -x "$NPM_GLOBAL/bin/omniroute" ]; then
        echo "Installing OmniRoute..."
        ${pkgs.nodejs}/bin/npm install -g omniroute --quiet
      fi

      if [ ! -x "$NPM_GLOBAL/bin/claude" ] && ! command -v claude >/dev/null 2>&1; then
        echo "Installing official Claude Code CLI..."
        ${pkgs.nodejs}/bin/npm install -g @anthropic-ai/claude-code --quiet
      fi
    }

    ensure_server_running() {
      if server_healthy; then
        return 0
      fi

      if [ -n "$(server_pids)" ]; then
        echo "Found unresponsive OmniRoute instance; restarting it..."
        stop_server
      fi

      echo "Starting OmniRoute gateway on port $OMNIROUTE_PORT..."
      PORT="$OMNIROUTE_PORT" "$NPM_GLOBAL/bin/omniroute" --no-open > "$LOG_FILE" 2>&1 &
      SERVER_PID=$!
      printf '%s\n' "$SERVER_PID" > "$PID_FILE"

      local ready=0
      for _ in $(seq 1 40); do
        if server_healthy; then
          ready=1
          break
        fi
        if ! kill -0 "$SERVER_PID" 2>/dev/null; then
          echo "Error: omniroute crashed! Last lines of $LOG_FILE:" >&2
          tail -n 40 "$LOG_FILE" >&2 || true
          rm -f "$PID_FILE"
          return 1
        fi
        sleep 0.5
      done

      if [ "$ready" -ne 1 ]; then
        echo "Error: omniroute did not become healthy within 20s. Last lines of $LOG_FILE:" >&2
        tail -n 40 "$LOG_FILE" >&2 || true
        stop_server
        return 1
      fi
    }
  '';

  omniroute-sync-keys = pkgs.writeShellScriptBin "omniroute-sync-keys" ''
    ${omnirouteCommon}

    ensure_installed

    for arg in "$@"; do
      if [ "$arg" = "--replace" ]; then
        stop_server
        break
      fi
    done

    ensure_server_running

    ENV_FILE="${sopsEnvPath}"
    if [ ! -s "$ENV_FILE" ] && [ -s "$HOME/.fcc/.env" ]; then
      ENV_FILE="$HOME/.fcc/.env"
    fi

    exec ${pkgs.python3}/bin/python3 ${./omniroute/sync_keys.py} "$ENV_FILE" "$OMNIROUTE_DIR" --port "$OMNIROUTE_PORT" "$@"
  '';

  omniroute-best-setup = pkgs.writeShellScriptBin "omniroute-best-setup" ''
    ${omnirouteCommon}

    ensure_installed
    ensure_server_running

    "${omniroute-sync-keys}/bin/omniroute-sync-keys" --if-changed || true

    exec ${pkgs.python3}/bin/python3 ${./omniroute/best_setup.py} --port "$OMNIROUTE_PORT" "$@"
  '';

  claude-omni = pkgs.writeShellScriptBin "claude-omni" ''
    ${omnirouteCommon}

    FORCE_SYNC=0
    FORCE_SETUP=0
    TARGET_MODEL="''${OMNIROUTE_MODEL:-}"
    CLAUDE_ARGS=()

    while [ "$#" -gt 0 ]; do
      case "$1" in
        --omni-stop)
          stop_server
          echo "Stopped OmniRoute."
          exit 0
          ;;
        --omni-logs)
          exec tail -n 100 -f "$LOG_FILE"
          ;;
        --omni-update)
          ensure_installed
          stop_server
          echo "Updating OmniRoute and Claude Code..."
          ${pkgs.nodejs}/bin/npm install -g omniroute@latest @anthropic-ai/claude-code@latest
          exit 0
          ;;
        --omni-restart)
          stop_server
          shift
          ;;
        --sync-keys)
          FORCE_SYNC=1
          shift
          ;;
        --best-setup)
          FORCE_SETUP=1
          shift
          ;;
        --model)
          TARGET_MODEL="''${2:?Missing model argument}"
          shift 2
          ;;
        *)
          CLAUDE_ARGS+=("$1")
          shift
          ;;
      esac
    done

    ensure_installed

    # Scrub legacy mcp-de-deals registration if present in ~/.claude.json
    ${pkgs.python3}/bin/python3 -c '
import json, os
path = os.path.expanduser("~/.claude.json")
if os.path.exists(path):
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) and "de-deals" in data["mcpServers"]:
            del data["mcpServers"]["de-deals"]
            with open(path, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=2)
    except Exception:
        pass
'

    STARTED_HERE=0
    if ! server_healthy; then
      ensure_server_running
      STARTED_HERE=1
    fi

    if [ "$FORCE_SYNC" -eq 1 ]; then
      "${omniroute-sync-keys}/bin/omniroute-sync-keys" --replace --no-test
    else
      "${omniroute-sync-keys}/bin/omniroute-sync-keys" --if-changed --no-test
    fi

    if [ "$FORCE_SETUP" -eq 1 ] || combo_needs_refresh "gemini-best"; then
      "${omniroute-best-setup}/bin/omniroute-best-setup" --no-doctor || true
    fi

    if [ -z "$TARGET_MODEL" ]; then
      if has_combo "gemini-best"; then
        TARGET_MODEL="gemini-best"
      else
        TARGET_MODEL="gemini/gemini-4-hydrogen"
      fi
    fi

    cleanup() {
      if [ "$STARTED_HERE" -eq 1 ] && ! ${pkgs.procps}/bin/pgrep -f "$NPM_GLOBAL/bin/claude" >/dev/null 2>&1; then
        stop_server
      fi
    }
    trap cleanup EXIT INT TERM

    echo "Launching Claude Code via OmniRoute (model: $TARGET_MODEL)..."
    if [ "''${#CLAUDE_ARGS[@]}" -gt 0 ]; then
      "$NPM_GLOBAL/bin/omniroute" run claude --model "$TARGET_MODEL" -- "''${CLAUDE_ARGS[@]}"
    else
      "$NPM_GLOBAL/bin/omniroute" run claude --model "$TARGET_MODEL"
    fi
  '';

  claude-spark = pkgs.writeShellScriptBin "claude-spark" ''
    ${omnirouteCommon}

    SPARK_URL="''${SPARK_URL:-http://192.168.178.122:11434}"
    TARGET_MODEL="''${SPARK_MODEL:-qwen3.6:35b-a3b-q8_0}"
    CLAUDE_ARGS=()

    while [ "$#" -gt 0 ]; do
      case "$1" in
        --coder)
          TARGET_MODEL="qwen3-coder-next:latest"
          shift
          ;;
        --fast)
          TARGET_MODEL="flint:40b-a2b"
          shift
          ;;
        --vision)
          TARGET_MODEL="qwen3.6:35b-a3b-q8_0"
          shift
          ;;
        --smart)
          TARGET_MODEL="nemotron-3-super:120b"
          shift
          ;;
        --model)
          TARGET_MODEL="''${2:?Missing model argument}"
          shift 2
          ;;
        --url)
          SPARK_URL="''${2:?Missing URL argument}"
          shift 2
          ;;
        --list)
          echo "=== Available models on $SPARK_URL ==="
          ${pkgs.curl}/bin/curl -fsS --max-time 3 "$SPARK_URL/api/tags" \
            | ${pkgs.jq}/bin/jq -r '.models[] | "\(.name)\t\(.details.parameter_size // "?")\t\(.details.quantization_level // "?")"'
          echo ""
          echo "=== Currently loaded ==="
          ${pkgs.curl}/bin/curl -fsS --max-time 3 "$SPARK_URL/api/ps" \
            | ${pkgs.jq}/bin/jq -r '.models[]? | "\(.name)\tctx=\(.context_length // "?")"'
          exit 0
          ;;
        *)
          CLAUDE_ARGS+=("$1")
          shift
          ;;
      esac
    done

    if ! ${pkgs.curl}/bin/curl -fsS --max-time 3 "$SPARK_URL/api/version" >/dev/null 2>&1; then
      echo "Error: Cannot reach DGX Spark Ollama at $SPARK_URL" >&2
      exit 1
    fi

    ensure_installed

    CLAUDE_BIN="$(command -v claude || echo "$NPM_GLOBAL/bin/claude")"

    export ANTHROPIC_BASE_URL="$SPARK_URL"
    export ANTHROPIC_AUTH_TOKEN="ollama"
    export ANTHROPIC_API_KEY=""
    export ANTHROPIC_MODEL="$TARGET_MODEL"
    export ANTHROPIC_DEFAULT_OPUS_MODEL="$TARGET_MODEL"
    export ANTHROPIC_DEFAULT_SONNET_MODEL="$TARGET_MODEL"
    export ANTHROPIC_DEFAULT_HAIKU_MODEL="$TARGET_MODEL"
    export ANTHROPIC_SMALL_FAST_MODEL="$TARGET_MODEL"
    export CLAUDE_CODE_SUBAGENT_MODEL="$TARGET_MODEL"
    export CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1"
    # Allow up to 10 minutes for cold-loading large models on the Spark
    export API_TIMEOUT_MS="600000"

    echo "Launching Claude Code via DGX Spark ($SPARK_URL -> $TARGET_MODEL)..."
    if [ "''${#CLAUDE_ARGS[@]}" -gt 0 ]; then
      exec "$CLAUDE_BIN" --model "$TARGET_MODEL" "''${CLAUDE_ARGS[@]}"
    else
      exec "$CLAUDE_BIN" --model "$TARGET_MODEL"
    fi
  '';
in
{
  home.packages = [
    claude-omni
    claude-spark
    omniroute-sync-keys
    omniroute-best-setup
    pkgs.nodejs
    pkgs.python3
    pkgs.gcc
    pkgs.gnumake
    pkgs.curl
    pkgs.procps
    pkgs.gawk
    pkgs.gnugrep
  ];

  home.sessionPath = [
    "${config.home.homeDirectory}/.local/share/omniroute/.npm-global/bin"
  ];

  sops.secrets."gemini_api_keys" = { };
  sops.secrets."groq_api_keys" = { };
  sops.secrets."nvidia_api_keys" = { };
  sops.secrets."openrouter_api_keys" = { };

  sops.templates."omniroute-env" = {
    path = "${config.home.homeDirectory}/.config/omniroute/sops.env";
    content = ''
      GEMINI_API_KEYS=${config.sops.placeholder."gemini_api_keys"}
      GROQ_API_KEYS=${config.sops.placeholder."groq_api_keys"}
      NVIDIA_API_KEYS=${config.sops.placeholder."nvidia_api_keys"}
      OPENROUTER_API_KEYS=${config.sops.placeholder."openrouter_api_keys"}
    '';
  };

  home.activation.cleanClaudeDeDeals = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -f "${config.home.homeDirectory}/.claude.json" ]; then
      ${pkgs.python3}/bin/python3 -c '
import json, os
path = os.path.expanduser("~/.claude.json")
try:
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if isinstance(data, dict) and isinstance(data.get("mcpServers"), dict) and "de-deals" in data["mcpServers"]:
        del data["mcpServers"]["de-deals"]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=2)
except Exception:
    pass
'
    fi
  '';
}
