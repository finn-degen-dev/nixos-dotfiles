{ pkgs, meta, ... }:

{
  boot.loader.efi.canTouchEfiVariables = true;
  boot.kernelParams = [ ];
  boot.loader.systemd-boot = {
    enable = true;
    configurationLimit = 20;
    editor = false;
  };

  zramSwap.enable = true;

  hardware.uinput.enable = true;
  boot.kernelModules = [ "uinput" ];

  boot.kernel.sysctl = {
    "fs.inotify.max_user_watches" = 524288;
    "fs.inotify.max_user_instances" = 512;
  };

  console.useXkbConfig = true;

  time.timeZone = "Europe/Berlin";

  hardware.enableRedistributableFirmware = true;
  services.fwupd.enable = true;
  hardware.rtl-sdr.enable = true;

  services.pcscd = {
    enable = true;
    plugins = [ pkgs.ccid ];
  };

  users.users.${meta.username} = {
    isNormalUser = true;
    extraGroups = [
      "wheel"
      "networkmanager"
      "video"
      "audio"
      "bluetooth"
      "dialout"
      "cdrom"
      "input"
      "render"
      "uinput"
      "kvm"
      "plugdev"
    ];
    home = "/home/${meta.username}";
  };

  sops.defaultSopsFile = ../../secrets/secrets.yaml;
  sops.age.keyFile = "/home/${meta.username}/.config/sops/age/keys.txt";

  # Support precompiled dynamically linked binaries (e.g. unity-cli, external sidecars)
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = with pkgs; [
    stdenv.cc.cc
    zlib
    fuse3
    icu
    nss
    openssl
    curl
    expat
  ];

  environment.systemPackages = with pkgs; [
    wget
    git
    pciutils
    lshw
    tree
    calibre
    gtk3
    mcp-nixos
  ];
}
