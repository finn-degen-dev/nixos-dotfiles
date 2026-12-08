{ config, pkgs, sops-nix, vicinae, nix-index-database, meta, ... }:

{
  imports = [
    vicinae.homeManagerModules.default
    sops-nix.homeManagerModules.sops
    nix-index-database.homeModules.default

    ./modules/home/dotfiles-path.nix
    ./modules/home/sops.nix

    ./modules/home/desktop/theme.nix
    ./modules/home/desktop/icons.nix
    ./modules/home/desktop/hyprland.nix
    ./modules/home/desktop/notifications.nix
    ./modules/home/desktop/vicinae.nix
    ./modules/home/desktop/nvim.nix
    ./modules/home/desktop/environment.nix
    ./modules/home/desktop/input-method.nix

    ./modules/home/terminal/git.nix
    ./modules/home/terminal/bash.nix
    ./modules/home/terminal/fzf.nix
    ./modules/home/terminal/direnv.nix
    ./modules/home/terminal/starship.nix
    ./modules/home/terminal/tools.nix

    ./modules/home/apps/alacritty.nix
    ./modules/home/apps/kitty.nix
    ./modules/home/apps/neovim.nix
    ./modules/home/apps/notes.nix
    ./modules/home/apps/librewolf.nix
    ./modules/home/apps/anki.nix
    ./modules/home/apps/unity.nix
    ./modules/home/apps/misc.nix
    ./modules/home/apps/cad.nix
    ./modules/home/apps/media.nix
    ./modules/home/apps/omniroute.nix
    ./modules/home/apps/todo.nix
    ./modules/home/apps/pkgripper/pkgripper.nix
    ./modules/home/apps/flatpak-auto-update.nix
    ./modules/home/apps/karaoke/default.nix
    ./modules/home/apps/kbm2pad.nix
    ./modules/home/apps/heroic.nix
    ./modules/home/apps/webapps.nix
    ./modules/home/apps/comms/default.nix
    ./modules/home/apps/paisa.nix
    ./modules/home/apps/employment-tracker.nix
    ./modules/home/apps/yt-radar.nix
    ./modules/home/apps/storage.nix
    ./modules/home/apps/video-pipeline/default.nix
    ./modules/home/apps/chinese365/default.nix
  ];

  home.username = meta.username;
  home.stateVersion = meta.stateVersion;

  xdg.configFile."Thunar/uca.xml" = {
    force = true;
    text = ''
      <?xml version="1.0" encoding="UTF-8"?>
      <actions>
        <action>
          <icon>localsend</icon>
          <name>Send via LocalSend</name>
          <command>localsend_app %F</command>
          <patterns>*</patterns>
          <directories/>
        </action>
      </actions>
    '';
  };
}
