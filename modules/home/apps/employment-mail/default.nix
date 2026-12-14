{ config, lib, pkgs, ... }:

let
  employmentDir = "${config.home.homeDirectory}/Employment";
  passwordPath = "${config.home.homeDirectory}/.config/employment-mail/.gmail-app-password";

  employment-mail = pkgs.writeShellApplication {
    name = "employment-mail";
    runtimeInputs = [ pkgs.python3 ];
    bashOptions = [ "nounset" "pipefail" ];
    text = ''
      export EMPLOYMENT_MAIL_DIR="''${EMPLOYMENT_MAIL_DIR:-${employmentDir}/mail}"
      export EMPLOYMENT_MAIL_IMAP_HOST="''${EMPLOYMENT_MAIL_IMAP_HOST:-imap.gmail.com}"
      export EMPLOYMENT_MAIL_SMTP_HOST="''${EMPLOYMENT_MAIL_SMTP_HOST:-smtp.gmail.com}"
      export EMPLOYMENT_MAIL_USER="''${EMPLOYMENT_MAIL_USER:-finn.degen.dev@gmail.com}"
      export EMPLOYMENT_MAIL_FROM_NAME="''${EMPLOYMENT_MAIL_FROM_NAME:-Finn Degen}"
      export EMPLOYMENT_MAIL_PASS_FILE="''${EMPLOYMENT_MAIL_PASS_FILE:-${passwordPath}}"
      exec python3 ${./employment_mail.py} "$@"
    '';
  };
in
{
  home.packages = [
    employment-mail
  ];

  sops.secrets."employment_gmail_app_password" = {
    path = passwordPath;
    mode = "0400";
  };

  # Write as a regular file (not a store symlink) so agy's workspace skill walker discovers it reliably
  home.activation.employmentMailSkill = lib.hm.dag.entryAfter [ "writeBoundary" ] ''
    SKILL_DIR="${employmentDir}/.agents/skills/employment-mail"
    mkdir -p "$SKILL_DIR"
    cp -f ${./SKILL.md} "$SKILL_DIR/SKILL.md"
    chmod 0644 "$SKILL_DIR/SKILL.md"
  '';
}
