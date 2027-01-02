{ pkgs, lib, ... }:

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
  systemd.services.NetworkManager-wait-online.enable = false;

  networking.nftables.enable = true;
  networking.firewall.checkReversePath = "loose";

  services.avahi = {
    enable = true;
    nssmdns4 = true;
    openFirewall = true;
  };

  environment.systemPackages = with pkgs; [
    wireguard-tools
    proton-vpn
  ];

  networking.hosts = {
    "192.168.178.162" = [ "deals.lan" "s5.lan" "deals.fritz.box" ];
  };
}
