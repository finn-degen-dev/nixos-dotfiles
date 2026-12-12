{ pkgs, ... }:

{
  programs.zoxide = {
    enable = true;
    enableBashIntegration = true;
  };

  programs.eza = {
    enable = true;
    enableBashIntegration = true;
    icons = "auto";
    git = true;
  };

  programs.bat = {
    enable = true;
  };

  programs.btop = {
    enable = true;
    settings = {
      color_theme = "Default";
      theme_background = false;
      vim_keys = true;
    };
  };

  programs.nix-index = {
    enable = true;
    enableBashIntegration = true;
  };

  programs.nix-index-database.comma.enable = true;

  home.packages = with pkgs; [
    ripgrep
    fd
    jq
    python3
    repomix
    antigravity-cli
  ];
}
