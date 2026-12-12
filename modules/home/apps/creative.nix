{ pkgs, lib, ... }:

let
  nvidia = import ../../../lib/nvidia.nix;

  obs-nvidia = nvidia.mkOffloadPackage {
    inherit pkgs lib;
    pkg = pkgs.obs-studio;
    bins = [ "obs" ];
    systemdUnit = "vidpipe-obs-watch.service";
  };

  kdenlive-nvidia = nvidia.mkOffloadPackage {
    inherit pkgs lib;
    pkg = pkgs.kdePackages.kdenlive;
    bins = [ "kdenlive" ];
  };

  blender-nvidia = nvidia.mkOffloadPackage {
    inherit pkgs lib;
    pkg = pkgs.blender;
    bins = [ "blender" ];
  };
in
{
  home.packages = with pkgs; [
    gifski
    aseprite
    tenacity
    gimp
    rawtherapee
    auto-editor
    blender-nvidia
    kdenlive-nvidia
    obs-nvidia
  ];

  xdg.desktopEntries."org.kde.kdenlive" = {
    name = "Kdenlive";
    genericName = "Video Editor";
    comment = "Free and open-source video editor";
    exec = "kdenlive %u";
    icon = "kdenlive";
    terminal = false;
    categories = [ "AudioVideo" "Video" "AudioVideoEditing" ];
  };
}
