{ config, pkgs, lib, palette, ... }:

let
  dotfiles = config.boredvoidater.dotfilesPath;

  hypridle-battery-suspend = pkgs.writeShellScriptBin "hypridle-battery-suspend" ''
    for ps_dir in /sys/class/power_supply/*; do
      [ -d "$ps_dir" ] || continue
      [ -r "$ps_dir/online" ] || continue
      ps_type=$(cat "$ps_dir/type" 2>/dev/null || true)
      if [ "$ps_type" = "Mains" ] || [ -z "$ps_type" ]; then
        online=$(cat "$ps_dir/online" 2>/dev/null || echo 0)
        if [ "$online" = "1" ]; then
          exit 0
        fi
      fi
    done
    exec systemctl suspend
  '';

  captive-portal-open = pkgs.writeShellScriptBin "captive-portal-open" ''
    PORTAL_URL="''${1:-http://detectportal.firefox.com/canonical.html}"
    TMP_DIR="$(${pkgs.coreutils}/bin/mktemp -d "''${XDG_RUNTIME_DIR:-/tmp}/captive-portal.XXXXXX")"
    trap '${pkgs.coreutils}/bin/rm -rf "$TMP_DIR"' EXIT
    ${pkgs.google-chrome}/bin/google-chrome-stable \
      --user-data-dir="$TMP_DIR" \
      --class="captive-portal" \
      --no-first-run \
      --no-default-browser-check \
      --no-proxy-server \
      "$PORTAL_URL"
  '';
in
{
  home.packages = with pkgs; [
    # Compositor, bar, lock & wallpaper
    awww
    waypaper
    wl-clipboard
    waybar
    hypridle
    hyprlock
    hyprsunset
    hypridle-battery-suspend

    # Desktop & Wayland utilities (keybinds, Waybar & Vicinae scripts)
    brightnessctl
    wireplumber
    pamixer
    bluetui
    grim
    slurp
    satty
    wf-recorder
    wl-clicker
    zbar
    tesseract
    hyprpicker
    zenity
    captive-portal-open
  ];

  # Seed a writable waypaper config so waypaper can persist selections and sync to ReGreet
  home.activation.waypaperConfig = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    WAYPAPER_DIR="${config.home.homeDirectory}/.config/waypaper"
    WAYPAPER_CONF="$WAYPAPER_DIR/config.ini"
    mkdir -p "$WAYPAPER_DIR"
    if [ ! -f "$WAYPAPER_CONF" ]; then
      cat > "$WAYPAPER_CONF" << 'EOF'
[Settings]
language = en
folder = ~/Pictures
monitors = All
wallpaper = ~/Pictures/wallpaper.jpg
show_path_in_tooltip = True
backend = awww
fill = fill
sort = name
color = ${palette.colors.base}
subfolders = True
all_subfolders = False
show_hidden = False
show_gifs_only = False
zen_mode = False
post_command = cp -f "$wallpaper" /var/lib/wallpaper/current && chmod 644 /var/lib/wallpaper/current
number_of_columns = 3
swww_transition_type = any
swww_transition_step = 63
swww_transition_angle = 0
swww_transition_duration = 1
swww_transition_fps = 60
EOF
    elif ${pkgs.gnugrep}/bin/grep -q '^backend = swaybg$' "$WAYPAPER_CONF"; then
      ${pkgs.gnused}/bin/sed -i 's/^backend = swaybg$/backend = awww/' "$WAYPAPER_CONF"
    fi
    if [ -d /var/lib/wallpaper ] && [ ! -e /var/lib/wallpaper/current ] && [ -f "${config.home.homeDirectory}/Pictures/wallpaper.jpg" ]; then
      cp -f "${config.home.homeDirectory}/Pictures/wallpaper.jpg" /var/lib/wallpaper/current
      chmod 644 /var/lib/wallpaper/current
    fi
  '';

  xdg.configFile.hypr = {
    source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/hypr";
  };

  xdg.configFile.waybar = {
    source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/waybar";
  };
}
