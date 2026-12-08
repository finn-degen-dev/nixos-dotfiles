{ palette, ... }:

let
  c = palette.colors;
in
{
  programs.starship = {
    enable = true;
    enableBashIntegration = true;
    settings = {
      add_newline = false;
      format = "$directory$git_branch$git_status$direnv$nix_shell$cmd_duration$line_break$character";

      directory = {
        style = "bold ${c.blue}";
        truncation_length = 3;
        truncation_symbol = "…/";
      };

      git_branch = {
        symbol = " ";
        style = "bold ${c.mauve}";
        format = "[$symbol$branch]($style) ";
      };

      git_status = {
        style = "bold ${c.yellow}";
        format = "([$all_status$ahead_behind]($style) )";
      };

      direnv = {
        disabled = false;
        symbol = "󱄅 ";
        style = "bold ${c.teal}";
        format = "[$symbol$loaded/$allowed]($style) ";
        allowed_msg = "allowed";
        not_allowed_msg = "blocked";
        denied_msg = "denied";
        loaded_msg = "direnv";
        unloaded_msg = "unloaded";
      };

      nix_shell = {
        symbol = " ";
        style = "bold ${c.accent}";
        format = "[$symbol$state( \\($name\\))]($style) ";
      };

      cmd_duration = {
        min_time = 2000;
        style = c.overlay1;
        format = "[took $duration]($style) ";
      };

      character = {
        success_symbol = "[❯](bold ${c.green})";
        error_symbol = "[❯](bold ${c.red})";
      };
    };
  };
}
