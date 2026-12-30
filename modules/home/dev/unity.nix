{ config, pkgs, lib, ... }:

let
  my-dotnet = with pkgs.dotnetCorePackages; combinePackages [ sdk_8_0 sdk_9_0 sdk_10_0 ];

  unity-fhs = pkgs.buildFHSEnv {
    name = "unity-fhs";

    targetPkgs = pkgs: (with pkgs; [
      gtk3
      glib
      atk
      cairo
      pango
      harfbuzz
      gdk-pixbuf
      fontconfig
      freetype
      libGL
      libGLU
      libglvnd
      mesa
      libdrm
      vulkan-loader
      wayland
      libxkbcommon
      zlib
      libxml2
      icu
      openssl
      ncurses
      expat
      dbus
      cups
      nss
      nspr
      krb5
      at-spi2-core
      libnotify
      libuuid
      libsecret
      libva
      libpulseaudio
      alsa-lib
      udev
      cpio
      curl
      cacert
      gnutar
      gzip
      clang
      git
      git-lfs
      xdg-utils
      gsettings-desktop-schemas
      hicolor-icon-theme
      lsb-release

      libx11
      libxcursor
      libxrandr
      libxi
      libxext
      libxfixes
      libxrender
      libxcb
      libxinerama
      libxxf86vm
      libxcomposite
      libxdamage
      libxtst
      libxscrnsaver
      libxshmfence

      stdenv.cc.cc.lib
    ])
    ++ lib.optional (pkgs ? libxml2_13) pkgs.libxml2_13
    ++ lib.optional (pkgs ? lttng-ust_2_12) pkgs.lttng-ust_2_12
    ++ lib.optional (pkgs ? libgbm) pkgs.libgbm
    ++ lib.optional (pkgs ? libice) pkgs.libice
    ++ lib.optional (pkgs ? libsm) pkgs.libsm;

    extraPreBwrapCmds = ''
      UNITY_TMP="''${XDG_CACHE_HOME:-$HOME/.cache}/unity-tmp"
      mkdir -p "$UNITY_TMP"
      chmod 700 "$UNITY_TMP"
    '';

    extraBwrapArgs = [
      ''--bind "$UNITY_TMP" /unity-tmp''
    ];

    profile = ''
      export LD_LIBRARY_PATH="/run/opengl-driver/lib:/run/opengl-driver-32/lib:/usr/lib64:/usr/lib:''${LD_LIBRARY_PATH:-}"
      export TMPDIR="/unity-tmp"
      export TEMP="/unity-tmp"
      export TMP="/unity-tmp"
    '';

    runScript = "bash";
  };

  unity-cli-wrapper = pkgs.writeShellApplication {
    name = "unity";
    runtimeInputs = [
      pkgs.curl
      pkgs.bash
      pkgs.coreutils
      pkgs.gnutar
      pkgs.gzip
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      RAW_DIR="$HOME/.local/share/unity-cli"
      UNITY_BIN="$RAW_DIR/unity"
      if [ -f "$HOME/.local/bin/unity" ] && [ ! -L "$HOME/.local/bin/unity" ]; then
        mkdir -p "$RAW_DIR"
        mv -f "$HOME/.local/bin/unity" "$UNITY_BIN"
      fi
      if [ ! -x "$UNITY_BIN" ]; then
        echo "Installing official Unity CLI to $UNITY_BIN..." >&2
        mkdir -p "$HOME/.local/bin" "$RAW_DIR"
        curl -fsSL https://unity.com/install.sh | UNITY_CLI_SKIP_SETUP=1 bash >&2
        if [ -f "$HOME/.local/bin/unity" ]; then
          mv -f "$HOME/.local/bin/unity" "$UNITY_BIN"
        fi
      fi
      # shellcheck disable=SC2016
      exec ${unity-fhs}/bin/unity-fhs -c 'export TMPDIR="/unity-tmp" TEMP="/unity-tmp" TMP="/unity-tmp"; exec "$HOME/.local/share/unity-cli/unity" "$@"' unity "$@"
    '';
  };

  unity-new-project = pkgs.writeShellApplication {
    name = "unity-new-project";
    runtimeInputs = [
      unity-cli-wrapper
      pkgs.coreutils
      pkgs.gnugrep
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      if [ "$#" -lt 1 ] || [ "''${1:-}" = "-h" ] || [ "''${1:-}" = "--help" ]; then
        echo "Usage: unity-new-project <ProjectName> [ParentDir]"
        echo "Default ParentDir: $HOME/Projects/Games"
        exit 0
      fi

      NAME="$1"
      PARENT_DIR="''${2:-$HOME/Projects/Games}"
      PROJECT_DIR="$PARENT_DIR/$NAME"

      if [ -e "$PROJECT_DIR" ]; then
        echo "Error: $PROJECT_DIR already exists." >&2
        exit 1
      fi

      mkdir -p "$PARENT_DIR"

      if [ -d "$HOME/.local/share/omniroute/.npm-global/bin" ]; then
        export PATH="$HOME/.local/share/omniroute/.npm-global/bin:$PATH"
      fi

      unity --version
      if unity --version 2>/dev/null | grep -qi "beta"; then
        echo "Updating Unity CLI from beta to latest release..."
        unity self-update || true
      fi

      if ! unity auth status >/dev/null 2>&1; then
        echo "Signing in to Unity..."
        unity auth login
      fi

      echo "Configuring Claude Code Unity plugin & skills..."
      if command -v claude >/dev/null 2>&1; then
        unity setup claude || true
      else
        echo "Note: 'claude' is not on PATH yet. Run 'claude-omni' once, then run 'unity setup claude' (or use /plugin inside Claude)."
        unity skill install claude-code --skill unity-cli || true
      fi

      echo "Creating Unity project '$NAME' in $PARENT_DIR..."
      cd "$PARENT_DIR" || exit 1
      unity projects create "$NAME" --output-dir "$PARENT_DIR" --no-cloud

      if [ -d "$PROJECT_DIR" ]; then
        if [ ! -f "$PROJECT_DIR/Packages/manifest.json" ] || ! grep -q '"com.unity.pipeline"' "$PROJECT_DIR/Packages/manifest.json"; then
          unity pipeline install --project-path "$PROJECT_DIR" || true
        fi

        if [ ! -f "$PROJECT_DIR/CLAUDE.md" ]; then
          cat > "$PROJECT_DIR/CLAUDE.md" <<'EOF'
# Unity Project Guide

## Unity Editor Control
Use the official `unity` CLI (`com.unity.pipeline`) via Bash instead of any legacy `com.unity.ai.assistant` MCP server.

- Check Editor connection: `unity status`
- Discover Editor commands: `unity command`
- Run live C# without full recompile: `unity command script eval --code "..."`
- Enter/stop Play Mode: `unity command editor.playmode start` / `stop`
- Run tests: `unity test`
- Open project with NVIDIA offload (when launching Editor directly): `nvidia-offload unity open . --accept-upgrades --until-ready`

If `unity status` reports Safe Mode or times out, fix C# compile errors first (Pipeline does not load in Safe Mode).
EOF
        fi

        echo ""
        echo "Project ready: $PROJECT_DIR"
        echo "Next steps:"
        echo "  cd \"$PROJECT_DIR\""
        echo "  nvidia-offload unity open . --until-ready"
        echo "  claude-omni"
      fi
    '';
  };

  unity-neovim-wrapper = pkgs.writeShellScriptBin "code" ''
    PROJECT_PATH="$1"

    if [ "$2" = "-g" ]; then
      FILE_ARG=$3
      FILE_PATH=$(echo "$FILE_ARG" | cut -d':' -f1)
      LINE=$(echo "$FILE_ARG" | cut -d':' -f2)
      exec ${pkgs.alacritty}/bin/alacritty --working-directory "$PROJECT_PATH" -e nvim "+$LINE" "$FILE_PATH"
    else
      exec ${pkgs.alacritty}/bin/alacritty --working-directory "$PROJECT_PATH" -e nvim .
    fi
  '';

  steam-test-run = pkgs.writeShellScriptBin "steam-test-run" ''
    TARGET="$1"
    if [ -z "$TARGET" ]; then
      echo "Usage: steam-test-run <path-to-unity-build.x86_64> [args...]"
      exit 1
    fi
    shift
    TARGET_ABS=$(realpath "$TARGET")
    TARGET_DIR=$(dirname "$TARGET_ABS")
    exec flatpak run --filesystem=host --command=bash com.valvesoftware.Steam -c "cd \"$TARGET_DIR\" && exec \"$TARGET_ABS\" \"\$@\"" -- "$@"
  '';

  my-unityhub = pkgs.unityhub.overrideAttrs (old: {
    buildInputs = (old.buildInputs or [ ]) ++ [ pkgs.makeWrapper ];
    postInstall = (old.postInstall or "") + ''
      wrapProgram $out/bin/unityhub \
        --prefix PATH : "${lib.makeBinPath [ pkgs.ffmpeg pkgs.android-tools pkgs.p7zip pkgs.git pkgs.git-lfs ]}"
    '';
  });
in
{
  home.packages = with pkgs; [
    my-unityhub
    unity-fhs
    # Prefer our FHS-wrapped Unity CLI over the /bin/unity bundled in unityhub 4.0+
    (lib.hiPrio unity-cli-wrapper)
    unity-new-project
    my-dotnet
    mono
    ffmpeg
    android-tools
    p7zip
    git-lfs
    unity-neovim-wrapper
    steam-test-run
  ];

  home.activation.migrateUnityCli = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    if [ -f "${config.home.homeDirectory}/.local/bin/unity" ] && [ ! -L "${config.home.homeDirectory}/.local/bin/unity" ]; then
      mkdir -p "${config.home.homeDirectory}/.local/share/unity-cli"
      mv -f "${config.home.homeDirectory}/.local/bin/unity" "${config.home.homeDirectory}/.local/share/unity-cli/unity"
    fi
  '';

  home.sessionVariables = {
    DOTNET_ROOT = "${my-dotnet}";
    UNITY_IGNORE_DKG = "1";
  };
}
