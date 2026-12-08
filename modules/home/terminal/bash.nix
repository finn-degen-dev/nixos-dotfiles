{ meta, ... }:

{
  programs.bash = {
    enable = true;
    shellAliases = {
      nrs = "nh os switch";
      n = "nvim";
      python = "python3";
      unityhub = "nvidia-offload unityhub";
      sops-edit = "nix shell nixpkgs#sops -c sops ~/nixos-dotfiles/secrets/secrets.yaml";

      update = "bash ~/nixos-dotfiles/config/vicinae/scripts/system-update.sh";
      update-local = "cd ~/nixos-dotfiles && nix flake update && nh os switch && nh clean all --keep-since 7d --keep 5 && sudo nix-store --optimise";
      clean = "storage-clean";

      pack = "cd ~/nixos-dotfiles && repomix";
      pack-full = "cd ~/nixos-dotfiles && repomix --no-dot-ignore --ignore 'secrets/**,config/nvim/lazy-lock.json,config/icons/**'";
      pack-tokens = "cd ~/nixos-dotfiles && repomix --token-count-tree 200 --no-files --stdout";
    };
  };
}
