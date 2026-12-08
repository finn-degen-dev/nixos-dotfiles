{
  description = "C# / .NET development environment";

  inputs = {
    nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";
  };

  outputs = { nixpkgs, ... }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" ];
      forAllSystems = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      devShells = forAllSystems (pkgs:
        let
          dotnetSdk = pkgs.dotnetCorePackages.sdk_9_0;
        in
        {
          default = pkgs.mkShell {
            packages = with pkgs; [
              dotnetSdk
              csharp-ls
              netcoredbg
            ];
            DOTNET_ROOT = "${dotnetSdk}";
          };
        });
    };
}
