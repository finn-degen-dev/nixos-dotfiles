{ config, pkgs, lib, palette, ... }:

let
  c = palette.colors;
  ntfyEnvPath = "${config.home.homeDirectory}/.config/ntfy/sops.env";

  ntfy-send = pkgs.writeShellApplication {
    name = "ntfy-send";
    runtimeInputs = [
      pkgs.curl
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      load_env_file() {
        local file="$1"
        [ -r "$file" ] || return 0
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
              [ -z "''${NTFY_URL:-}" ] && [ -n "$v" ] && NTFY_URL="$v"
              ;;
            NTFY_TOKEN)
              [ -z "''${NTFY_TOKEN:-}" ] && [ -n "$v" ] && NTFY_TOKEN="$v"
              ;;
          esac
        done < "$file"
      }

      load_env_file "${ntfyEnvPath}"
      load_env_file "''${XDG_CONFIG_HOME:-$HOME/.config}/nikon-deals.env"

      TITLE=""
      PRIORITY=""
      TAGS=""
      CLICK=""
      TARGET_URL="''${NTFY_URL:-}"

      while [ "$#" -gt 0 ]; do
        case "$1" in
          -t|--title)
            TITLE="''${2:?Missing --title argument}"
            shift 2
            ;;
          -p|--priority)
            PRIORITY="''${2:?Missing --priority argument}"
            shift 2
            ;;
          --tags)
            TAGS="''${2:?Missing --tags argument}"
            shift 2
            ;;
          --click)
            CLICK="''${2:?Missing --click argument}"
            shift 2
            ;;
          --url)
            TARGET_URL="''${2:?Missing --url argument}"
            shift 2
            ;;
          --)
            shift
            break
            ;;
          -h|--help)
            echo "Usage: ntfy-send [-t TITLE] [-p PRIORITY] [--tags TAGS] [--click URL] [--url NTFY_URL] [MESSAGE...]"
            exit 0
            ;;
          *)
            break
            ;;
        esac
      done

      if [ -z "$TARGET_URL" ]; then
        echo "ntfy-send: NTFY_URL is not configured (add ntfy_url to SOPS secrets)." >&2
        exit 1
      fi

      if [[ "$TARGET_URL" != http://* && "$TARGET_URL" != https://* ]]; then
        TARGET_URL="https://ntfy.sh/''${TARGET_URL#/}"
      fi
      TARGET_URL="''${TARGET_URL%/}"

      if [ "$#" -gt 0 ]; then
        BODY="$*"
      elif [ ! -t 0 ]; then
        BODY="$(cat)"
      else
        echo "ntfy-send: message body required (pass as argument or via stdin)." >&2
        exit 1
      fi

      CURL_ARGS=(-fsS -o /dev/null --max-time 15)
      [ -n "''${NTFY_TOKEN:-}" ] && CURL_ARGS+=(-H "Authorization: Bearer $NTFY_TOKEN")
      [ -n "$TITLE" ] && CURL_ARGS+=(-H "Title: $TITLE")
      [ -n "$PRIORITY" ] && CURL_ARGS+=(-H "Priority: $PRIORITY")
      [ -n "$TAGS" ] && CURL_ARGS+=(-H "Tags: $TAGS")
      [ -n "$CLICK" ] && CURL_ARGS+=(-H "Click: $CLICK")

      printf '%s' "$BODY" | curl "''${CURL_ARGS[@]}" --data-binary @- "$TARGET_URL"
    '';
  };

  ntfy-listener = pkgs.writeShellApplication {
    name = "ntfy-listener";
    runtimeInputs = [
      pkgs.python3
      pkgs.libnotify
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      exec python3 ${./ntfy-listener.py} "$@"
    '';
  };

  ntfy-history = pkgs.writeShellScriptBin "ntfy-history" ''
    exec ${ntfy-listener}/bin/ntfy-listener --history "$@"
  '';

  dotfiles-ci-watch = pkgs.writeShellApplication {
    name = "dotfiles-ci-watch";
    runtimeInputs = [
      pkgs.gh
      pkgs.jq
      pkgs.git
      pkgs.libnotify
      pkgs.coreutils
    ];
    text = ''
      REPO="finn-degen-dev/nixos-dotfiles"
      DOTFILES_DIR="$HOME/nixos-dotfiles"

      if gh auth status >/dev/null 2>&1; then
        RUN_JSON="$(gh run list -R "$REPO" --workflow=maintenance.yml --limit 1 --json databaseId,status,conclusion 2>/dev/null || true)"
        if [ -n "$RUN_JSON" ]; then
          STATUS="$(printf '%s' "$RUN_JSON" | jq -r '.[0].status // ""')"
          CONCLUSION="$(printf '%s' "$RUN_JSON" | jq -r '.[0].conclusion // ""')"
          RUN_ID="$(printf '%s' "$RUN_JSON" | jq -r '.[0].databaseId // ""')"
          if [ "$STATUS" = "completed" ] && [ -n "$CONCLUSION" ] && [ "$CONCLUSION" != "success" ]; then
            notify-send -u critical -i dialog-error \
              "NixOS CI Failed ($CONCLUSION)" \
              "maintenance.yml run #$RUN_ID failed.\nInspect: gh run view $RUN_ID --log-failed | tail -n 100" || true
          fi
        fi
      fi

      if [ -d "$DOTFILES_DIR/.git" ] && [ -f "$DOTFILES_DIR/flake.lock" ]; then
        LOCK_TS="$(git -C "$DOTFILES_DIR" log -1 --format=%ct -- flake.lock 2>/dev/null || true)"
        if [[ "$LOCK_TS" =~ ^[0-9]+$ ]]; then
          AGE_DAYS=$(( ( $(date +%s) - LOCK_TS ) / 86400 ))
          if [ "$AGE_DAYS" -ge 14 ]; then
            notify-send -u normal -i system-software-update \
              "NixOS Updates Stale" \
              "flake.lock is $AGE_DAYS days old. Run 'update' or check CI." || true
          fi
        fi
      fi
    '';
  };
in
{
  options.boredvoidater.ntfy = {
    envFile = lib.mkOption {
      type = lib.types.str;
      readOnly = true;
      default = ntfyEnvPath;
      description = "Path to the SOPS-rendered ntfy environment file.";
    };

    sendPackage = lib.mkOption {
      type = lib.types.package;
      readOnly = true;
      default = ntfy-send;
      description = "CLI wrapper package for publishing ntfy notifications.";
    };
  };

  config = {
    sops.secrets."ntfy_url" = { };
    sops.secrets."ntfy_token" = { };

    sops.templates."ntfy-env" = {
      path = ntfyEnvPath;
      mode = "0400";
      content = ''
        NTFY_URL=${config.sops.placeholder."ntfy_url"}
        NTFY_TOKEN=${config.sops.placeholder."ntfy_token"}
      '';
    };

    services.mako = {
      enable = true;
      settings = {
        font = "${palette.font.mono} 11";
        background-color = "${c.mantle}ee";
        text-color = c.text;
        border-color = "#2c2d35";
        border-radius = 10;
        border-size = 1;
        padding = "12";
        default-timeout = 5000;
        layer = "overlay";
      };
    };

    services.batsignal = {
      enable = true;
      extraArgs = [
        "-w" "15"
        "-c" "8"
        "-d" "3"
        "-D" "systemctl suspend"
      ];
    };

    systemd.user.services.batsignal.Install.WantedBy = lib.mkForce [ "default.target" ];

    systemd.user.services.ntfy-listener = {
      Unit = {
        Description = "Subscribe to ntfy topic, show desktop notifications, and archive locally";
        After = [ "network-online.target" "graphical-session.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        ExecStart = "${ntfy-listener}/bin/ntfy-listener";
        Restart = "always";
        RestartSec = 5;
      };
      Install = {
        WantedBy = [ "default.target" ];
      };
    };

    systemd.user.services.dotfiles-ci-watch = {
      Unit = {
        Description = "Check dotfiles CI status and flake.lock freshness";
        After = [ "network-online.target" "graphical-session.target" ];
        Wants = [ "network-online.target" ];
      };
      Service = {
        Type = "oneshot";
        ExecStart = "${dotfiles-ci-watch}/bin/dotfiles-ci-watch";
        Nice = 19;
      };
    };

    systemd.user.timers.dotfiles-ci-watch = {
      Unit = {
        Description = "Daily dotfiles CI health check";
      };
      Timer = {
        Unit = "dotfiles-ci-watch.service";
        OnBootSec = "3min";
        OnUnitActiveSec = "24h";
        Persistent = true;
      };
      Install = {
        WantedBy = [ "timers.target" ];
      };
    };

    home.packages = with pkgs; [
      libnotify
      ntfy-send
      ntfy-listener
      ntfy-history
      dotfiles-ci-watch
    ];
  };
}
