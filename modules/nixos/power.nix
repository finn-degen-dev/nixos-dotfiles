{ pkgs, meta, ... }:

let
  powerSupplyPerms = pkgs.writeShellScript "power-supply-perms" ''
    for f in \
      /sys/class/power_supply/BAT*/charge_control_start_threshold \
      /sys/class/power_supply/BAT*/charge_control_end_threshold \
      /sys/class/power_supply/BAT*/charge_behaviour \
      /sys/bus/platform/drivers/ideapad_acpi/*/conservation_mode
    do
      if [ -e "$f" ]; then
        ${pkgs.coreutils}/bin/chgrp wheel "$f"
        ${pkgs.coreutils}/bin/chmod 664 "$f"
      fi
    done

    # Wake Waybar's power-mode watcher immediately on AC plug/unplug events
    for pid_file in /run/user/*/waybar-watches/power.pid; do
      if [ -r "$pid_file" ]; then
        pid=$(${pkgs.coreutils}/bin/cat "$pid_file" 2>/dev/null || true)
        if [ -n "$pid" ]; then
          kill -USR1 "$pid" 2>/dev/null || true
        fi
      fi
    done
  '';
in
{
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
    # Allow wheel users to toggle battery charge thresholds/bypass
    SUBSYSTEM=="power_supply", ACTION=="add|change", RUN+="${powerSupplyPerms}"
    # Allow USB controllers/hubs attached to the NVIDIA GPU (0x10de) to suspend so the dGPU can reach D3cold
    ACTION=="add|bind|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", SUBSYSTEMS=="pci", ATTRS{vendor}=="0x10de", TEST=="power/control", ATTR{power/control}="auto", GOTO="usb_pm_end"
    # Keep all other USB peripherals and internal/external hubs awake
    ACTION=="add|bind|change", SUBSYSTEM=="usb", ENV{DEVTYPE}=="usb_device", TEST=="power/control", ATTR{power/control}="on"
    LABEL="usb_pm_end"
  '';

  environment.systemPackages = [
    pkgs.libsmbios
  ];

  security.sudo.extraRules = [
    {
      users = [ meta.username ];
      commands = [
        {
          command = "${pkgs.libsmbios}/bin/smbios-battery-ctl";
          options = [ "NOPASSWD" ];
        }
      ];
    }
  ];
}
