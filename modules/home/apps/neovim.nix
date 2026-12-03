{ pkgs, ... }:

{
  programs.neovim = {
    enable = true;
    defaultEditor = true;
    viAlias = true;
    vimAlias = true;
    withRuby = false;
    withPython3 = false;
    sideloadInitLua = true;  # <-- This prevents HM from trying to generate init.lua

    extraPackages = with pkgs; [

      gnumake
      gcc
      cmake
      unzip
      gzip
      curl
      wget


      ripgrep # Fast text search (Telescope)
      fd # Fast file search (Telescope)
      wl-clipboard # Wayland Clipboard support
      tree-sitter # TreeSitter CLI



      lua-language-server
      stylua


      nil # Nix LSP
      nixpkgs-fmt # Nix formatter
      marksman # Markdown LSP


      python3
      pyright
      black # Python formatter


      nodejs
      typescript-language-server
      prettier


      shfmt
      shellcheck


      csharp-ls
      netcoredbg
    ];
  };
}
