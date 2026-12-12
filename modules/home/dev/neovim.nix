{ config, pkgs, ... }:

let
  dotfiles = config.boredvoidater.dotfilesPath;
in
{
  programs.neovim = {
    enable = true;
    defaultEditor = true;
    viAlias = true;
    vimAlias = true;
    withRuby = false;
    withPython3 = false;
    sideloadInitLua = true; # Prevents Home Manager from generating init.lua

    extraPackages = with pkgs; [
      # Build & fetch tools
      gnumake
      gcc
      cmake
      unzip
      gzip
      curl
      wget

      # Search, clipboard & parsing
      ripgrep
      fd
      wl-clipboard
      tree-sitter

      # Lua
      lua-language-server
      stylua

      # Nix & Markdown
      nil
      nixpkgs-fmt
      marksman

      # Python
      python3
      pyright
      black

      # JavaScript / TypeScript
      nodejs
      typescript-language-server
      prettier

      # Shell
      shfmt
      shellcheck

      # C# / .NET
      csharp-ls
      netcoredbg
    ];
  };

  xdg.configFile.nvim = {
    source = config.lib.file.mkOutOfStoreSymlink "${dotfiles}/nvim";
  };
}
