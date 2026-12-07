{ pkgs, palette, ... }:

{
  i18n.inputMethod = {
    enable = true;
    type = "fcitx5";
    fcitx5 = {
      waylandFrontend = true;
      # Started via Hyprland after dbus-update-activation-environment sets WAYLAND_DISPLAY
      systemd.enable = false;
      addons = with pkgs; [
        fcitx5-gtk
        qt6Packages.fcitx5-chinese-addons
      ];
      settings = {
        inputMethod = {
          GroupOrder."0" = "Default";
          "Groups/0" = {
            Name = "Default";
            "Default Layout" = "de";
            DefaultIM = "keyboard-de";
          };
          "Groups/0/Items/0".Name = "keyboard-de";
          "Groups/0/Items/1".Name = "pinyin";
        };
        addons = {
          classicui.globalSection = {
            Theme = "default-dark";
            Font = "${palette.font.mono} 12";
          };
        };
      };
    };
  };
}
