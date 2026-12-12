{ ... }:

{
  imports = [
    ./core.nix
    ./nix.nix
    ./security.nix
    ./networking.nix
    ./power.nix
    ./gpu.nix
    ./eac.nix
    ./desktop.nix
    ./audio.nix
    ./flatpak.nix
    ./storage.nix
    ./ios.nix
  ];
}
