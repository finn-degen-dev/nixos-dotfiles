{
  description = "NixOS from Scratch";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

    home-manager = {
      url = "github:nix-community/home-manager/master";
      inputs.nixpkgs.follows = "nixpkgs";
    };
    sops-nix = {
      url = "github:Mic92/sops-nix";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    nix-flatpak.url = "github:gmodena/nix-flatpak";

    vicinae.url = "github:vicinaehq/vicinae";

    ytm-player.url = "github:peternaame-boop/ytm-player";

    lanzaboote = {
      url = "github:nix-community/lanzaboote";
      inputs.nixpkgs.follows = "nixpkgs";
    };

    eacnix = {
      url = "github:samos667/eacnix";
      inputs.nixpkgs.follows = "nixpkgs";
      inputs.lanzaboote.follows = "lanzaboote";
    };

    nix-index-database = {
      url = "github:nix-community/nix-index-database";
      inputs.nixpkgs.follows = "nixpkgs";
    };
  };

  outputs = { self, nixpkgs, home-manager, sops-nix, nix-flatpak, vicinae, ytm-player, lanzaboote, eacnix, nix-index-database, ... }:
    let
      system = "x86_64-linux";
      meta = import ./lib/meta.nix;
      palette = import ./lib/palette.nix;

      customOverlay = final: prev: {
        nchat-patched = prev.nchat.overrideAttrs (old: {
          cmakeFlags = (old.cmakeFlags or [ ]) ++ [
            "-DHAS_TELEGRAM=OFF"
            "-DHAS_DUMMY=OFF"
            "-DHAS_TESTS=OFF"
          ];
          doCheck = false;
          postPatch = (old.postPatch or "") + ''
            cp ${./modules/home/apps/nchat/inline_media.h} src/inline_media.h
            cp ${./modules/home/apps/nchat/inline_media.cpp} src/inline_media.cpp
            cp ${./modules/home/apps/nchat/audio_info.go} lib/wmchat/go/audio_info.go
            ${prev.python3}/bin/python3 ${./modules/home/apps/nchat/patch.py}
          '';
        });

        concord-tui-fixed = prev.concord-tui.overrideAttrs (old: {
          buildInputs = (old.buildInputs or [ ]) ++ [ prev.zstd ];
        });

        # skia-aseprite fails to compile with Clang 23 (__builtin_ia32_vcvtph2ps256 removed)
        skia-aseprite = prev.skia-aseprite.override {
          clangStdenv = prev.llvmPackages_21.stdenv;
        };

        # waypaper 2.8 ships stale 2.7 package metadata, tripping pythonMetadataCheckPhase
        waypaper = prev.waypaper.overrideAttrs (_: {
          dontCheckPythonMetadata = true;
        });
      };

      ciPkgs = import nixpkgs {
        inherit system;
        config = {
          allowUnfree = true;
          nvidia.acceptLicense = true;
        };
        overlays = [ customOverlay ];
      };
    in
    {
      templates = {
        python = {
          path = ./templates/python;
          description = "Python development environment with uv and direnv";
        };
        csharp = {
          path = ./templates/csharp;
          description = "C# / .NET development environment with direnv";
        };
        node = {
          path = ./templates/node;
          description = "Node.js / TypeScript development environment with direnv";
        };
      };

      packages.${system} = {
        nchat-patched = ciPkgs.nchat-patched;
        concord-tui-fixed = ciPkgs.concord-tui-fixed;
        aseprite = ciPkgs.aseprite;
        hplipWithPlugin = ciPkgs.hplipWithPlugin;
        ytm-player-full = ytm-player.packages.${system}.ytm-player-full;
      };

      nixosConfigurations = {
        ${meta.hostname} = nixpkgs.lib.nixosSystem {
          inherit system;
          specialArgs = { inherit meta palette; };

          modules = [
            ./configuration.nix
            lanzaboote.nixosModules.lanzaboote
            eacnix.nixosModules.default
            home-manager.nixosModules.home-manager
            sops-nix.nixosModules.sops
            nix-flatpak.nixosModules.nix-flatpak

            {
              nixpkgs.overlays = [ customOverlay ];
              nixpkgs.config.allowUnfree = true;
              nixpkgs.config.nvidia.acceptLicense = true;
              home-manager = {
                useGlobalPkgs = true;
                useUserPackages = true;
                extraSpecialArgs = { inherit sops-nix vicinae ytm-player nix-index-database meta palette; };
                users.${meta.username} = import ./home.nix;
                backupFileExtension = "backup";
              };
            }
          ];
        };
      };
    };
}
