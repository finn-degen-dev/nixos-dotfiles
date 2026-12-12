{ pkgs, ... }:

{
  home.packages = with pkgs; [
    # Virtualization
    quickemu
    qemu-utils

    # Reverse engineering & SDR
    ghidra
    gqrx
    sdrpp
    rtl_433
  ];
}
