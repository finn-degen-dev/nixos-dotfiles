{ pkgs, config, lib, meta, ... }:

let
  cloudflareCaptiveDns = pkgs.writeShellScript "cloudflare-captive-dns" ''
    PATH="${lib.makeBinPath [ pkgs.coreutils pkgs.networkmanager pkgs.openresolv ]}"
    ACTION="''${2:-}"
    STATE="''${CONNECTIVITY_STATE:-}"

    apply_cloudflare() {
      printf 'nameserver 1.1.1.1\nnameserver 1.0.0.1\nnameserver 2606:4700:4700::1111\n' | resolvconf -a lo.cloudflare
    }

    clear_cloudflare() {
      resolvconf -d lo.cloudflare -f >/dev/null 2>&1 || true
    }

    case "$ACTION" in
      connectivity-change)
        case "$STATE" in
          FULL|full) apply_cloudflare ;;
          *) clear_cloudflare ;;
        esac
        ;;
      up)
        clear_cloudflare
        if [ "$(nmcli -g CONNECTIVITY general 2>/dev/null || true)" = "full" ]; then
          apply_cloudflare
        fi
        ;;
      down)
        case "$(nmcli -t -f STATE general 2>/dev/null || true)" in
          connected*) ;;
          *) clear_cloudflare ;;
        esac
        ;;
    esac
  '';
in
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

  console = {
    useXkbConfig = true;
  };

  networking.networkmanager = {
    enable = true;
    settings = {
      connectivity = {
        uri = "http://nmcheck.gnome.org/check_network_status.txt";
        response = "NetworkManager is online";
        interval = 120;
      };
    };
    dispatcherScripts = [
      {
        type = "basic";
        source = cloudflareCaptiveDns;
      }
    ];
  };

  # Disable NetworkManager-wait-online to speed up boot (~5.5s saved)
  # Network will come up in background, apps can handle transient connectivity
  systemd.services.NetworkManager-wait-online.enable = false;
  networking.nftables.enable = true;

  time.timeZone = "Europe/Berlin";

  hardware.enableRedistributableFirmware = true;
  services.fwupd.enable = true;
  hardware.rtl-sdr.enable = true;

  # Power management and thermal tuning (TLP + tlp-pd replaces power-profiles-daemon & powertop)
  services.upower.enable = true;
  services.power-profiles-daemon.enable = false;
  services.tlp = {
    enable = true;
    pd.enable = true;
    settings = {
      TLP_AUTO_SWITCH = 0;
      TLP_PROFILE_DEFAULT = "BAL";
      PLATFORM_PROFILE_ON_AC = "performance";
      PLATFORM_PROFILE_ON_BAT = "balanced";
      PLATFORM_PROFILE_ON_SAV = "quiet";
      CPU_ENERGY_PERF_POLICY_ON_AC = "balance_performance";
      CPU_ENERGY_PERF_POLICY_ON_BAT = "balance_power";
      CPU_ENERGY_PERF_POLICY_ON_SAV = "balance_power";
      CPU_BOOST_ON_AC = 1;
      CPU_BOOST_ON_BAT = 1;
      CPU_BOOST_ON_SAV = 0;
      CPU_HWP_DYN_BOOST_ON_AC = 1;
      CPU_HWP_DYN_BOOST_ON_BAT = 1;
      CPU_HWP_DYN_BOOST_ON_SAV = 1;
      WIFI_PWR_ON_AC = "off";
      WIFI_PWR_ON_BAT = "on";
      SOUND_POWER_SAVE_ON_AC = 0;
      SOUND_POWER_SAVE_ON_BAT = 1;
      USB_AUTOSUSPEND = 0;
      RESTORE_THRESHOLDS_ON_BAT = 1;
    };
  };
  services.thermald.enable = true;
  services.logind.settings.Login = {
    HandleLidSwitch = "suspend";
    HandleLidSwitchExternalPower = "ignore";
    HandleLidSwitchDocked = "ignore";
  };

  services.udev.extraRules = ''
    # Allow USB controllers/hubs attached to the NVIDIA GPU (0x10de) to suspend so the dGPU can reach D3cold
    ACTION=="add|bind|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", SUBSYSTEMS=="pci", ATTRS{vendor}=="0x10de", TEST=="power/control", ATTR{power/control}="auto", GOTO="usb_pm_end"
    # Keep all other USB peripherals and internal/external hubs awake
    ACTION=="add|bind|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", TEST=="power/control", ATTR{power/control}="on"
    LABEL="usb_pm_end"
  '';

  environment.systemPackages = with pkgs; [
    wget git pciutils lshw tree calibre wireguard-tools proton-vpn gtk3
    libsmbios
    mcp-nixos
  ];

  networking.firewall.checkReversePath = "loose";

  services.pcscd = {
    enable = true;
    plugins = [ pkgs.ccid ];
  };

  users.users.boredvoidater = {
    isNormalUser = true;
    extraGroups = [ "wheel" "networkmanager" "video" "audio" "bluetooth" "dialout" "cdrom" "input" "render" "uinput" "kvm" "plugdev"];
    home = "/home/boredvoidater";
  };

  nix.settings.experimental-features = [ "nix-command" "flakes" ];
  nix.optimise.automatic = true;

  # Handled by nix-index-database in Home Manager
  programs.command-not-found.enable = false;

  programs.nh = {
    enable = true;
    clean = {
      enable = true;
      extraArgs = "--keep-since 7d --keep 5";
    };
    flake = "/home/${meta.username}/nixos-dotfiles";
  };

  sops.defaultSopsFile = ../../secrets/secrets.yaml;
  sops.age.keyFile = "/home/boredvoidater/.config/sops/age/keys.txt";

  environment.sessionVariables = {
    XDG_CURRENT_DESKTOP = "Hyprland";
    XDG_SESSION_TYPE = "wayland";
    XDG_SESSION_DESKTOP = "Hyprland";
    NIXOS_OZONE_WL = "1";
  };

  # Support precompiled dynamically linked binaries (e.g. unity-cli, external sidecars)
  programs.nix-ld.enable = true;
  programs.nix-ld.libraries = with pkgs; [
    stdenv.cc.cc zlib fuse3 icu nss openssl curl expat
  ];

  security.sudo.extraRules = [
    {
      users = [ "boredvoidater" ];
      commands = [
        {
          command = "${pkgs.libsmbios}/bin/smbios-battery-ctl";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
