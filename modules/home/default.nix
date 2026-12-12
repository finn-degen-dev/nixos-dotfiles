{ ... }:

{
  imports = [
    ./dotfiles-path.nix
    ./sops.nix

    ./desktop
    ./terminal
    ./dev
    ./apps
  ];
}
