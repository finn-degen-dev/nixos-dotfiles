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
    CLAUDE_FREE_DIR="$HOME/.local/share/free-claude-code"
    mkdir -p "$CLAUDE_FREE_DIR"

    export UV_INSTALL_DIR="$CLAUDE_FREE_DIR/.uv"
    export UV_TOOL_DIR="$CLAUDE_FREE_DIR/.uv-tools"
    export UV_TOOL_BIN_DIR="$CLAUDE_FREE_DIR/.uv-bin"
    UV_BIN="$UV_INSTALL_DIR/uv"

    export NPM_CONFIG_PREFIX="$CLAUDE_FREE_DIR/.npm-global"
    export PATH="$NPM_CONFIG_PREFIX/bin:$PATH"

    if [ -d "$CLAUDE_FREE_DIR/.git" ]; then
      echo "Migrating from old git-based installation to uv package..."
      rm -rf "$CLAUDE_FREE_DIR"/* "$CLAUDE_FREE_DIR"/.* 2>/dev/null || true
      mkdir -p "$CLAUDE_FREE_DIR"
    fi

    if [ ! -x "$UV_BIN" ]; then
        echo "Installing standalone uv..."
        ${pkgs.curl}/bin/curl -LsSf https://astral.sh/uv/install.sh | env INSTALLER_NO_MODIFY_PATH=1 UV_INSTALL_DIR="$UV_INSTALL_DIR" sh
    fi

    if ! ${pkgs.procps}/bin/pgrep -f "fcc-server" > /dev/null; then
        "$UV_BIN" self update --quiet 2>/dev/null || true
        echo "Installing / Updating free-claude-code wrapper..."
        "$UV_BIN" tool install --force free-claude-code --quiet
    fi

    if ! command -v claude >/dev/null 2>&1; then
        echo "Installing official Claude Code CLI..."
        ${pkgs.nodejs}/bin/npm install -g @anthropic-ai/claude-code --quiet
    fi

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
servers["de-deals"] = {
    "type": "stdio",
    "command": "mcp-de-deals",
    "args": []
}
with open(path, "w") as f:
    json.dump(data, f, indent=2)
'

    if ! ${pkgs.procps}/bin/pgrep -f "fcc-server" > /dev/null; then
        echo "Starting fcc-server proxy..."
        "$UV_TOOL_BIN_DIR/fcc-server" > "$CLAUDE_FREE_DIR/proxy.log" 2>&1 &

        sleep 2

        if ! ${pkgs.procps}/bin/pgrep -f "fcc-server" > /dev/null; then
          echo "Error: fcc-server crashed! Check proxy.log in $CLAUDE_FREE_DIR for details."
          cat "$CLAUDE_FREE_DIR/proxy.log"
          exit 1
        fi
    else
        echo "fcc-server is already running. Connecting to existing instance..."
    fi

    if [ ! -f "$CLAUDE_FREE_DIR/.configured" ] && [ ! -L "$HOME/.fcc/.env" ]; then
      echo "--------------------------------------------------------"
      echo "Opening the local Admin UI in your browser..."
      echo "Please configure your API keys (e.g. OpenRouter, etc.)."
      echo "--------------------------------------------------------"

      ADMIN_URL=$(${pkgs.gnugrep}/bin/grep -oE "http://(127\.0\.0\.1|localhost):[0-9]+/admin" "$CLAUDE_FREE_DIR/proxy.log" | head -n 1)
      if [ -z "$ADMIN_URL" ]; then
         ADMIN_URL="http://127.0.0.1:8082/admin"
      fi

      ${pkgs.xdg-utils}/bin/xdg-open "$ADMIN_URL" || true
      read -p "Once you click 'Apply' in the browser, press [Enter] here to launch Claude Code..."
      touch "$CLAUDE_FREE_DIR/.configured"
    fi

    echo "Launching Claude Code via fcc-claude..."
    "$UV_TOOL_BIN_DIR/fcc-claude" "$@"

    if ! ${pkgs.procps}/bin/pgrep -f "fcc-claude" > /dev/null; then
        ${pkgs.procps}/bin/pkill -f "fcc-server" 2>/dev/null || true
    fi
  '';
in
{
  home.packages = [
    claude-free
    mcp-de-deals
    pkgs.nodejs
    pkgs.xdg-utils
    pkgs.gnugrep
    pkgs.procps
  ];

  home.sessionPath = [
    "${config.home.homeDirectory}/.local/share/free-claude-code/.npm-global/bin"
  ];

  sops.secrets."fcc_env" = {
    path = "${config.home.homeDirectory}/.fcc/.env";
  };
}
