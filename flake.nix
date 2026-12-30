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

        # fastmcp 3.4.7 fails OAuth proxy storage tests in pytestCheckPhase
        pythonPackagesExtensions = (prev.pythonPackagesExtensions or [ ]) ++ [
          (pyFinal: pyPrev: prev.lib.optionalAttrs (pyPrev ? fastmcp) {
            fastmcp = pyPrev.fastmcp.overridePythonAttrs (_: {
              doCheck = false;
            });
          })
        ];

        # rpm 6.1.0's rpm2cpio (symlinked to rpm2archive) pads stdout to 10 KiB libarchive blocks;
        # GNU cpio exits on TRAILER!!! and triggers EPIPE ("Error writing archive: Write error") under pipefail
        rpm = prev.rpm.overrideAttrs (old: {
          postInstall = (old.postInstall or "") + ''
            if [ -L "$out/bin/rpm2cpio" ] && [ -x "$out/bin/rpm2archive" ]; then
              rm -f "$out/bin/rpm2cpio"
              cat > "$TMPDIR/rpm2cpio-wrapper.c" <<'EOF'
#include <errno.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

#ifndef PATH_MAX
#define PATH_MAX 4096
#endif

int main(int argc, char **argv) {
  char exe[PATH_MAX];
  ssize_t len = readlink("/proc/self/exe", exe, sizeof(exe) - 1);
  if (len <= 0) {
    perror("readlink");
    return 1;
  }
  exe[len] = '\0';

  char *slash = strrchr(exe, '/');
  if (!slash) {
    fprintf(stderr, "rpm2cpio: cannot determine binary directory\n");
    return 1;
  }

  size_t dir_len = (size_t)(slash - exe);
  char target[PATH_MAX];
  int n = snprintf(target, sizeof(target), "%.*s/rpm2archive", (int)dir_len, exe);
  if (n < 0 || (size_t)n >= sizeof(target)) {
    fprintf(stderr, "rpm2cpio: path too long\n");
    return 1;
  }

  int pfd[2];
  if (pipe(pfd) != 0) {
    perror("pipe");
    return 1;
  }

  signal(SIGPIPE, SIG_IGN);

  pid_t pid = fork();
  if (pid < 0) {
    perror("fork");
    return 1;
  }

  if (pid == 0) {
    if (dup2(pfd[1], STDOUT_FILENO) < 0) {
      perror("dup2");
      _exit(127);
    }
    close(pfd[0]);
    close(pfd[1]);
    signal(SIGPIPE, SIG_DFL);

    char **child_argv = malloc((size_t)(argc + 1) * sizeof(char *));
    if (!child_argv) {
      _exit(127);
    }
    child_argv[0] = exe;
    for (int i = 1; i < argc; i++) {
      child_argv[i] = argv[i];
    }
    child_argv[argc] = NULL;

    execv(target, child_argv);
    perror("execv");
    _exit(127);
  }

  close(pfd[1]);

  char buf[65536];
  int stdout_closed = 0;
  int write_err = 0;
  for (;;) {
    ssize_t r = read(pfd[0], buf, sizeof(buf));
    if (r < 0) {
      if (errno == EINTR) continue;
      perror("read");
      write_err = 1;
      break;
    }
    if (r == 0) break;

    ssize_t off = 0;
    while (!stdout_closed && off < r) {
      ssize_t w = write(STDOUT_FILENO, buf + off, (size_t)(r - off));
      if (w < 0) {
        if (errno == EINTR) continue;
        if (errno == EPIPE) {
          stdout_closed = 1;
          break;
        }
        perror("write");
        write_err = 1;
        stdout_closed = 1;
        break;
      }
      off += w;
    }
  }
  close(pfd[0]);

  int status = 0;
  while (waitpid(pid, &status, 0) < 0) {
    if (errno != EINTR) {
      perror("waitpid");
      return 1;
    }
  }

  if (write_err) return 1;
  if (WIFEXITED(status)) return WEXITSTATUS(status);
  if (WIFSIGNALED(status)) return 128 + WTERMSIG(status);
  return 1;
}
EOF
              "$CC" -O2 -Wall -Wextra -o "$out/bin/rpm2cpio" "$TMPDIR/rpm2cpio-wrapper.c"
            fi
          '';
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
