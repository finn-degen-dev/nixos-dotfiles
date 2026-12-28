{ pkgs, lib, palette, ... }:

let
  c = palette.colors;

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
    dotfiles-ci-watch
  ];
}
