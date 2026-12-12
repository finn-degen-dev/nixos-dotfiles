let
  offloadEnv = ''
    unset __EGL_VENDOR_LIBRARY_FILENAMES
    export __NV_PRIME_RENDER_OFFLOAD=1
    export __NV_PRIME_RENDER_OFFLOAD_PROVIDER=NVIDIA-G0
    export __GLX_VENDOR_LIBRARY_NAME=nvidia
    export __VK_LAYER_NV_optimus=NVIDIA_only
    export VK_LOADER_DRIVERS_SELECT='*nvidia*'
    export LD_LIBRARY_PATH="/run/opengl-driver/lib''${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
  '';
in
{
  inherit offloadEnv;

  mkOffloadPackage = { pkgs, lib, pkg, bins, systemdUnit ? null }:
    pkgs.symlinkJoin {
      name = "${pkg.pname or "app"}-nvidia";
      paths = [ pkg ];
      postBuild = ''
        ${lib.concatMapStringsSep "\n" (bin: ''
          if [ -e "$out/bin/${bin}" ]; then
            target=$(readlink -f "$out/bin/${bin}")
            rm -f "$out/bin/${bin}"
            {
              printf '#!%s\n' "${pkgs.runtimeShell}"
              printf '%s\n' ${lib.escapeShellArg offloadEnv}
              ${if systemdUnit != null then ''
                printf '%s\n' \
                  "_watch_started=0" \
                  "if ! ${pkgs.systemd}/bin/systemctl --user is-active --quiet ${lib.escapeShellArg systemdUnit} 2>/dev/null; then" \
                  "  if ${pkgs.systemd}/bin/systemctl --user start ${lib.escapeShellArg systemdUnit} >/dev/null 2>&1; then" \
                  "    _watch_started=1" \
                  "  fi" \
                  "fi" \
                  "_cleanup_watch() {" \
                  "  if [ \"\$_watch_started\" -eq 1 ]; then" \
                  "    ${pkgs.systemd}/bin/systemctl --user stop ${lib.escapeShellArg systemdUnit} >/dev/null 2>&1 || true" \
                  "  fi" \
                  "}" \
                  "trap _cleanup_watch EXIT INT TERM" \
                  "rc=0"
                printf '%q "$@" || rc=$?\n' "$target"
                printf 'exit "$rc"\n'
              '' else ''
                printf 'exec %q "$@"\n' "$target"
              ''}
            } > "$out/bin/${bin}"
            chmod +x "$out/bin/${bin}"
          fi
        '') bins}
        if [ -d "$out/share/applications" ]; then
          for desktop in "$out/share/applications"/*.desktop; do
            [ -e "$desktop" ] || continue
            if [ -L "$desktop" ]; then
              cp --remove-destination "$(readlink -f "$desktop")" "$desktop"
            fi
            chmod +w "$desktop"
            ${lib.concatMapStringsSep "\n" (bin: ''
              sed -i -E "s|^Exec=${pkg}/bin/${bin}|Exec=$out/bin/${bin}|g; s|^TryExec=${pkg}/bin/${bin}|TryExec=$out/bin/${bin}|g" "$desktop"
            '') bins}
          done
        fi
      '';
    };
}
