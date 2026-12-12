{ meta, ... }:

{
  imports = [
    ./hardware-configuration.nix
    ./modules/nixos
  ];

  networking.hostName = meta.hostname;
  system.stateVersion = meta.stateVersion;
}
