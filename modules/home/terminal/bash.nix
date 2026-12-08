{ meta, ... }:

{
  programs.readline = {
    enable = true;
    variables = {
      editing-mode = "vi";
      show-mode-in-prompt = true;
      keyseq-timeout = 50;
      completion-ignore-case = true;
      completion-map-case = true;
      show-all-if-ambiguous = true;
      colored-stats = true;
      colored-completion-prefix = true;
      mark-symlinked-directories = true;
      blink-matching-paren = true;
    };
    extraConfig = ''
      $if term=linux
        set vi-ins-mode-string \1\e[?0c\2
        set vi-cmd-mode-string \1\e[?8c\2
      $else
        set vi-ins-mode-string "\1\e[6 q\2"
        set vi-cmd-mode-string "\1\e[2 q\2"
      $endif

      $if mode=vi
        set keymap vi-command
        "\C-l": clear-screen
        "k": history-search-backward
        "j": history-search-forward

        set keymap vi-insert
        "\C-l": clear-screen
        "\C-a": beginning-of-line
        "\C-e": end-of-line
        "\C-w": backward-kill-word
        "\e[A": history-search-backward
        "\e[B": history-search-forward
      $endif
    '';
  };

  programs.bash = {
    enable = true;
    enableCompletion = true;
    historySize = 50000;
    historyFileSize = 100000;
    historyControl = [ "erasedups" "ignoredups" "ignorespace" ];
    historyIgnore = [ "ls" "ll" "la" "cd" "pwd" "exit" "clear" "history" ];
    shellOptions = [
      "histappend"
      "cmdhist"
      "checkwinsize"
      "extglob"
      "globstar"
    ];
    initExtra = ''
      # Prevent Ctrl+S from freezing terminal output
      [[ $- == *i* ]] && stty -ixon
    '';
    shellAliases = {
      nrs = "nh os switch";
      n = "nvim";
      python = "python3";
      unityhub = "nvidia-offload unityhub";
      sops-edit = "nix shell nixpkgs#sops -c sops ~/nixos-dotfiles/secrets/secrets.yaml";

      update = "bash ~/nixos-dotfiles/config/vicinae/scripts/system-update.sh";
      update-local = "cd ~/nixos-dotfiles && nix flake update && nh os switch";
      clean = "storage-clean";

      pack = "cd ~/nixos-dotfiles && repomix";
      pack-full = "cd ~/nixos-dotfiles && repomix --no-dot-ignore --ignore 'secrets/**,config/nvim/lazy-lock.json,config/icons/**'";
      pack-tokens = "cd ~/nixos-dotfiles && repomix --token-count-tree 200 --no-files --stdout";
    };
  };
}
