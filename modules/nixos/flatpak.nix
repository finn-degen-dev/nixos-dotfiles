{ pkgs, ... }:

{
  services.flatpak = {
    enable = true;

    remotes = [{
      name = "flathub";
      location = "https://dl.flathub.org/repo/flathub.flatpakrepo";
    }];

    packages = [
      "com.ultimaker.cura"
      "org.jdownloader.JDownloader"
      "moe.karaokes.mugen"
      "com.boxy_svg.BoxySVG"
      "org.rayforge.rayforge"
      "info.portfolio_performance.PortfolioPerformance"
    ];

    # Disable onActivation to prevent blocking boot (was taking ~65s)
    # Flatpaks will be installed/updated in background via flatpak-system-helper
    update.onActivation = false;
  };
}
