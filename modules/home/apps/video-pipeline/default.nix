{ config, pkgs, lib, palette, ... }:

let
  c = palette.colors;

  pythonEnv = pkgs.python3.withPackages (ps: [
    ps.websockets
    ps.pillow
  ]);

  vidpipeSrc = pkgs.runCommand "vidpipe-src" { } ''
    mkdir -p $out/lib/vidpipe
    cp ${./vidpipe.py} $out/lib/vidpipe/vidpipe.py
    cp ${./vidpipe_kdenlive.py} $out/lib/vidpipe/vidpipe_kdenlive.py
  '';

  vidpipe = pkgs.writeShellApplication {
    name = "vidpipe";
    runtimeInputs = [
      pythonEnv
      pkgs.ffmpeg
      pkgs.whisper-cpp
      pkgs.auto-editor
      pkgs.libnotify
      pkgs.zenity
      pkgs.wl-clipboard
      pkgs.coreutils
    ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      exec ${pythonEnv}/bin/python3 ${vidpipeSrc}/lib/vidpipe/vidpipe.py "$@"
    '';
  };

  obs-cp = pkgs.writeShellScriptBin "obs-cp" ''
    exec ${vidpipe}/bin/vidpipe obs checkpoint "$@"
  '';

  obs-redo = pkgs.writeShellScriptBin "obs-redo" ''
    exec ${vidpipe}/bin/vidpipe obs redo "$@"
  '';

  obs-note = pkgs.writeShellScriptBin "obs-note" ''
    exec ${vidpipe}/bin/vidpipe obs note "$@"
  '';

  vidprep = pkgs.writeShellScriptBin "vidprep" ''
    exec ${vidpipe}/bin/vidpipe prep "$@"
  '';

  vidbuild = pkgs.writeShellScriptBin "vidbuild" ''
    exec ${vidpipe}/bin/vidpipe build "$@"
  '';
in
{
  home.packages = [
    vidpipe
    obs-cp
    obs-redo
    obs-note
    vidprep
    vidbuild
  ];

  xdg.configFile."vidpipe/defaults.json".text = builtins.toJSON {
    palette = {
      base = c.base;
      mantle = c.mantle;
      surface0 = c.surface0;
      surface1 = c.surface1;
      border = c.border;
      accent = c.accent;
      text = c.text;
      subtext0 = c.subtext0;
      font = palette.font.mono;
    };
    obs = {
      host = "127.0.0.1";
      port = 4455;
    };
    whisper = {
      language = "de";
      model = "medium";
      prompt = "NixOS, Hyprland, Waybar, Neovim, Kdenlive, OBS, Terminal, Flake, Git, Linux, Home Manager, Wayland";
    };
  };

  # Started and stopped on-demand by the OBS wrapper in creative.nix
  systemd.user.services.vidpipe-obs-watch = {
    Unit = {
      Description = "OBS WebSocket & Hyprland Cursor Companion for vidpipe";
      After = [ "graphical-session.target" ];
    };
    Service = {
      ExecStart = "${vidpipe}/bin/vidpipe obs watch";
      Restart = "on-failure";
      RestartSec = 5;
    };
  };
}
