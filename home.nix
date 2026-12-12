{ sops-nix, vicinae, nix-index-database, meta, ... }:

{
  imports = [
    vicinae.homeManagerModules.default
    sops-nix.homeManagerModules.sops
    nix-index-database.homeModules.default

    ./modules/home
  ];

  home.username = meta.username;
  home.stateVersion = meta.stateVersion;
}
