{ meta, ... }:

{
  nix.daemonCPUSchedPolicy = "batch";
  nix.daemonIOSchedClass = "best-effort";
  nix.daemonIOSchedPriority = 7;

  nix.optimise.automatic = true;

  nix.settings = {
    experimental-features = [ "nix-command" "flakes" ];
    max-jobs = "auto";
    cores = 0;

    http-connections = 50;
    max-substitution-jobs = 32;
    download-buffer-size = 67108864;
    connect-timeout = 5;
    narinfo-cache-negative-ttl = 60;

    extra-substituters = [
      "https://cache.nixos-cuda.org"
      "https://vicinae.cachix.org"
      "https://boredvoidater-dotfiles.cachix.org"
    ];
    trusted-substituters = [
      "https://cache.nixos.org"
      "https://cache.nixos-cuda.org"
      "https://vicinae.cachix.org"
      "https://boredvoidater-dotfiles.cachix.org"
    ];
    trusted-public-keys = [
      "cache.nixos.org-1:6NCHdD59X431o0gWypbMrAURkbJ16ZPMQFGspcDShjY="
      "cache.nixos-cuda.org:74DUi4Ye579gUqzH4ziL9IyiJBlDpMRn9MBN8oNan9M="
      "vicinae.cachix.org-1:1kDrfienkGHPYbkpNj1mWTr7Fm1+zcenzgTizIcI3oc="
      "boredvoidater-dotfiles.cachix.org-1:Lw1knkMWYS0Zdc/xpPT+98s0nNio12ziYASKjps5790="
    ];
  };

  # Handled by nix-index-database in Home Manager
  programs.command-not-found.enable = false;

  programs.nh = {
    enable = true;
    clean = {
      enable = true;
      extraArgs = "--keep-since 7d --keep 5";
    };
    flake = "/home/${meta.username}/nixos-dotfiles";
  };
}
