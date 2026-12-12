{ pkgs, lib, ... }:

let
  localsend-wrapped = pkgs.symlinkJoin {
    name = "localsend";
    paths = [ pkgs.localsend ];
    nativeBuildInputs = [ pkgs.makeWrapper ];
    postBuild = ''
      for bin in $out/bin/*; do
        if [ -e "$bin" ]; then
          target=$(readlink -f "$bin")
          rm -f "$bin"
          makeWrapper "$target" "$bin" \
            --prefix LD_LIBRARY_PATH : "${lib.makeLibraryPath [ pkgs.zlib pkgs.stdenv.cc.cc.lib ]}"
        fi
      done
    '';
  };
in
{
  home.packages = with pkgs; [
    obsidian
    todoist
    localsend-wrapped
    bitwarden-desktop
    ente-auth

    # Anki & CJK fonts for Chinese hanzi
    # Add-ons: 1771074083 Review Heatmap, 876946123 Pass/Fail 2,
    #          738807903 More Overview Stats 2.1, 1240761427 Chinese Support V4
    anki-bin
    noto-fonts-cjk-sans
    source-han-serif
  ];
}
