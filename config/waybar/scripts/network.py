#!/usr/bin/env python3
import html
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path

USER = os.environ.get("USER", "")
EXTRA_PATH = f"/run/current-system/sw/bin:/etc/profiles/per-user/{USER}/bin"
os.environ["PATH"] = f"{EXTRA_PATH}:{os.environ.get('PATH', '')}"

WIFI_ICONS = ["󰤯", "󰤟", "󰤢", "󰤥", "󰤨"]
ICON_WIFI_OFF = "󰤮"
ICON_WIFI_DISCONNECTED = "󰤫"
ICON_WIFI_PORTAL = "󰤩"
ICON_LAN = "󰈀"
ICON_LOCK = "󰌾"
ICON_OPEN = "󰿆"


def read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="ignore").strip()
    except OSError:
        return ""


def run_cmd(args: list[str], timeout: float = 4.0) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            args,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except Exception as exc:
        return subprocess.CompletedProcess(args, 1, "", str(exc))


def split_nmcli_escaped(line: str) -> list[str]:
    fields: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "\\" and i + 1 < n:
            cur.append(line[i + 1])
            i += 2
        elif ch == ":":
            fields.append("".join(cur))
            cur = []
            i += 1
        else:
            cur.append(ch)
            i += 1
    fields.append("".join(cur))
    return fields


def notify(title: str, body: str, urgency: str = "normal") -> None:
    run_cmd(["notify-send", "-u", urgency, "-i", "network-wireless", title, body], timeout=2.0)


def is_power_saver() -> bool:
    runtime_dir = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    mode = read_text(Path(runtime_dir) / "power-mode" / "effective_mode")
    if mode:
        return mode == "power-saver"
    epp = read_text(Path("/sys/devices/system/cpu/cpufreq/policy0/energy_performance_preference"))
    return epp == "power"


def signal_watch() -> None:
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    pid_str = read_text(runtime_dir / "waybar-watches" / "network.pid")
    if pid_str.isdigit():
        try:
            os.kill(int(pid_str), signal.SIGUSR1)
        except OSError:
            pass


def wifi_signal_icon(sig: int) -> str:
    sig = max(0, min(100, sig))
    if sig >= 80:
        return WIFI_ICONS[4]
    if sig >= 60:
        return WIFI_ICONS[3]
    if sig >= 40:
        return WIFI_ICONS[2]
    if sig >= 20:
        return WIFI_ICONS[1]
    return WIFI_ICONS[0]


def get_resolv_dns() -> list[str]:
    servers: list[str] = []
    for line in read_text(Path("/etc/resolv.conf")).splitlines():
        line = line.strip()
        if line.startswith("nameserver "):
            srv = line.split(None, 1)[1].strip()
            if srv and srv not in servers:
                servers.append(srv)
    return servers[:3]


def get_device_ips(dev: str) -> list[str]:
    res = run_cmd(["nmcli", "-t", "-f", "IP4.ADDRESS", "device", "show", dev], timeout=2.0)
    ips: list[str] = []
    for line in res.stdout.splitlines():
        parts = split_nmcli_escaped(line)
        if len(parts) >= 2 and parts[1]:
            ips.append(parts[1].split("/")[0])
    return ips


def get_wifi_signal(dev: str) -> tuple[str, int]:
    res = run_cmd(
        ["nmcli", "-t", "-f", "IN-USE,SSID,SIGNAL", "device", "wifi", "list", "ifname", dev, "--rescan", "no"],
        timeout=2.5,
    )
    for line in res.stdout.splitlines():
        parts = split_nmcli_escaped(line)
        if len(parts) >= 3 and parts[0].strip() == "*":
            sig = int(parts[2]) if parts[2].isdigit() else 0
            return parts[1], sig
    return "", 0


def get_network_state() -> dict:
    dev_res = run_cmd(["nmcli", "-t", "-f", "DEVICE,TYPE,STATE,CONNECTION", "device", "status"], timeout=2.0)
    eth_devs: list[dict] = []
    wifi_devs: list[dict] = []

    for line in dev_res.stdout.splitlines():
        parts = split_nmcli_escaped(line)
        if len(parts) < 4:
            continue
        dev, dtype, state, conn = parts[0], parts[1], parts[2], parts[3]
        if dtype == "ethernet":
            carrier = read_text(Path(f"/sys/class/net/{dev}/carrier")) == "1"
            ips = get_device_ips(dev) if state.startswith("connected") else []
            eth_devs.append({
                "device": dev,
                "state": state,
                "connection": conn,
                "carrier": carrier,
                "ips": ips,
            })
        elif dtype == "wifi":
            ips = get_device_ips(dev) if state.startswith("connected") else []
            ssid, sig = get_wifi_signal(dev) if state.startswith("connected") else ("", 0)
            wifi_devs.append({
                "device": dev,
                "state": state,
                "connection": conn,
                "ssid": ssid or conn,
                "signal": sig,
                "ips": ips,
            })

    radio_res = run_cmd(["nmcli", "radio", "wifi"], timeout=1.5)
    wifi_enabled = radio_res.stdout.strip() == "enabled"

    conn_res = run_cmd(["nmcli", "-g", "CONNECTIVITY", "general"], timeout=1.5)
    connectivity = conn_res.stdout.strip().lower() or "unknown"

    dns_servers = get_resolv_dns()

    return {
        "ethernet": eth_devs,
        "wifi": wifi_devs,
        "wifi_enabled": wifi_enabled,
        "connectivity": connectivity,
        "dns": dns_servers,
    }


def build_payload() -> str:
    st = get_network_state()
    eth_conn = next((d for d in st["ethernet"] if d["state"].startswith("connected")), None)
    wifi_conn = next((d for d in st["wifi"] if d["state"].startswith("connected")), None)
    connectivity = st["connectivity"]
    dns = st["dns"]

    dns_label = "Cloudflare (1.1.1.1)" if any(s in ("1.1.1.1", "1.0.0.1") for s in dns) else (", ".join(dns) if dns else "None")

    icons: list[str] = []
    css_class = "offline"

    if connectivity == "portal":
        css_class = "portal"
        if eth_conn:
            icons.append(ICON_LAN)
        icons.append(ICON_WIFI_PORTAL)
    elif eth_conn or wifi_conn:
        css_class = "ethernet" if eth_conn else "wifi"
        if eth_conn:
            icons.append(ICON_LAN)
        if wifi_conn:
            icons.append(wifi_signal_icon(wifi_conn["signal"]))
    elif not st["wifi_enabled"]:
        icons.append(ICON_WIFI_OFF)
    else:
        icons.append(ICON_WIFI_DISCONNECTED)

    lines: list[str] = []
    if connectivity == "portal":
        lines.append("Captive Portal — Sign-in required")
    elif connectivity == "full":
        lines.append("Network: Online")
    elif connectivity == "limited":
        lines.append("Network: Connected (No Internet)")
    else:
        lines.append("Network: Offline")

    for e in st["ethernet"]:
        if e["state"].startswith("connected"):
            ip_str = ", ".join(e["ips"]) or "no IP"
            lines.append(f"{ICON_LAN} {html.escape(e['device'])}: {html.escape(e['connection'])} ({ip_str})")
        elif e["carrier"]:
            lines.append(f"{ICON_LAN} {html.escape(e['device'])}: Cable plugged in ({html.escape(e['state'])})")
        else:
            lines.append(f"{ICON_LAN} {html.escape(e['device'])}: Unplugged")

    for w in st["wifi"]:
        if w["state"].startswith("connected"):
            ip_str = ", ".join(w["ips"]) or "no IP"
            w_icon = wifi_signal_icon(w["signal"])
            lines.append(f"{w_icon} {html.escape(w['ssid'])} ({w['signal']}%) — {ip_str}")
        elif not st["wifi_enabled"]:
            lines.append(f"{ICON_WIFI_OFF} Wi-Fi: Disabled")
        else:
            lines.append(f"{ICON_WIFI_DISCONNECTED} Wi-Fi: Disconnected")

    lines.append(f"DNS: {html.escape(dns_label)}")
    lines.append("Click: Network Menu • Right-click: nmtui")

    return json.dumps({
        "text": "  ".join(icons),
        "class": css_class,
        "tooltip": "\n".join(lines),
    })


def watch_loop() -> None:
    runtime_dir = Path(os.environ.get("XDG_RUNTIME_DIR") or "/tmp")
    watch_dir = runtime_dir / "waybar-watches"
    watch_dir.mkdir(parents=True, exist_ok=True)
    pid_file = watch_dir / "network.pid"
    pid_file.write_text(str(os.getpid()), encoding="utf-8")

    r_fd, w_fd = os.pipe()
    os.set_blocking(r_fd, False)
    os.set_blocking(w_fd, False)
    signal.set_wakeup_fd(w_fd, warn_on_full_buffer=False)
    signal.signal(signal.SIGUSR1, lambda _sig, _frame: None)

    running = True

    def stop_handler(_sig, _frame) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop_handler)
    signal.signal(signal.SIGINT, stop_handler)

    mon = subprocess.Popen(
        ["nmcli", "monitor"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        bufsize=0,
    )
    mon_fd = mon.stdout.fileno() if mon.stdout else None
    if mon_fd is not None:
        os.set_blocking(mon_fd, False)

    def drain_ready(ready_fds: list[int]) -> None:
        nonlocal mon_fd
        if r_fd in ready_fds:
            try:
                os.read(r_fd, 4096)
            except BlockingIOError:
                pass
        if mon_fd is not None and mon_fd in ready_fds:
            try:
                data = os.read(mon_fd, 4096)
                if not data and mon.poll() is not None:
                    mon_fd = None
            except BlockingIOError:
                pass
            except OSError:
                mon_fd = None

    last_payload: str | None = None
    try:
        while running:
            payload = build_payload()
            if payload != last_payload:
                print(payload, flush=True)
                last_payload = payload

            interval = 60.0 if (mon_fd is not None or is_power_saver()) else 15.0
            fds = [r_fd] + ([mon_fd] if mon_fd is not None else [])
            try:
                rlist, _, _ = select.select(fds, [], [], interval)
            except InterruptedError:
                rlist = []

            if rlist:
                drain_ready(rlist)
                # Coalesce rapid nmcli monitor state transitions into a single refresh
                deadline = time.monotonic() + 0.6
                while running and time.monotonic() < deadline:
                    fds = [r_fd] + ([mon_fd] if mon_fd is not None else [])
                    try:
                        more, _, _ = select.select(fds, [], [], 0.15)
                    except InterruptedError:
                        break
                    if not more:
                        break
                    drain_ready(more)
    finally:
        signal.set_wakeup_fd(-1)
        if mon.poll() is None:
            mon.terminate()
            try:
                mon.wait(timeout=1.5)
            except subprocess.TimeoutExpired:
                mon.kill()
        for fd in (r_fd, w_fd):
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            if pid_file.exists() and pid_file.read_text(encoding="utf-8").strip() == str(os.getpid()):
                pid_file.unlink()
        except OSError:
            pass


def dmenu(items: list[str], placeholder: str) -> str:
    res = subprocess.run(
        ["vicinae", "dmenu", "--placeholder", placeholder],
        input="\n".join(items),
        capture_output=True,
        text=True,
        check=False,
    )
    return res.stdout.strip()


def prompt_password(ssid: str) -> str | None:
    if shutil.which("zenity"):
        res = subprocess.run(
            [
                "zenity",
                "--password",
                "--title",
                f"Wi-Fi Password — {ssid}",
                "--text",
                f"Enter password for '{ssid}':",
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode != 0:
            return None
        return res.stdout.rstrip("\n")
    return None


def open_captive_portal() -> None:
    notify("Captive Portal", "Opening sign-in page...")
    if shutil.which("captive-portal-open"):
        subprocess.run(["captive-portal-open"], check=False)
    else:
        subprocess.run(["xdg-open", "http://detectportal.firefox.com/canonical.html"], check=False)
    run_cmd(["nmcli", "networking", "connectivity", "check"], timeout=6.0)
    signal_watch()


def list_connections() -> list[dict]:
    res = run_cmd(["nmcli", "-t", "-f", "UUID,NAME,TYPE,DEVICE,AUTOCONNECT", "connection", "show"], timeout=3.0)
    conns: list[dict] = []
    for line in res.stdout.splitlines():
        parts = split_nmcli_escaped(line)
        if len(parts) < 5:
            continue
        conns.append({
            "uuid": parts[0],
            "name": parts[1],
            "type": parts[2],
            "device": parts[3],
            "autoconnect": parts[4] == "yes",
        })
    return conns


def scan_wifi(rescan: bool = False) -> list[dict]:
    args = ["nmcli", "-t", "-f", "IN-USE,SSID,SECURITY,SIGNAL", "device", "wifi", "list"]
    args.extend(["--rescan", "yes" if rescan else "no"])
    res = run_cmd(args, timeout=12.0 if rescan else 3.0)
    by_ssid: dict[str, dict] = {}
    for line in res.stdout.splitlines():
        parts = split_nmcli_escaped(line)
        if len(parts) < 4:
            continue
        in_use = parts[0].strip() == "*"
        ssid = parts[1].strip()
        if not ssid:
            continue
        sec = parts[2].strip()
        sig = int(parts[3]) if parts[3].isdigit() else 0
        prev = by_ssid.get(ssid)
        if prev is None or in_use or (not prev["in_use"] and sig > prev["signal"]):
            by_ssid[ssid] = {
                "in_use": in_use,
                "ssid": ssid,
                "security": sec,
                "signal": sig,
            }
    if not by_ssid and not rescan:
        return scan_wifi(rescan=True)
    return sorted(by_ssid.values(), key=lambda x: (not x["in_use"], -x["signal"], x["ssid"].lower()))


def manage_profiles_menu(st: dict) -> None:
    conns = list_connections()
    if not conns:
        notify("Network Profiles", "No saved NetworkManager profiles found.")
        return

    entries: list[tuple[str, dict]] = []
    for c in conns:
        kind = "LAN" if "ethernet" in c["type"] else ("Wi-Fi" if "wireless" in c["type"] else c["type"])
        active = f" [active on {c['device']}]" if c["device"] else ""
        auto = "" if c["autoconnect"] else " [no-autoconnect]"
        label = f"[{kind}] {c['name']}{active}{auto}"
        entries.append((label, c))

    choice = dmenu([l for l, _ in entries], "Select Saved Profile to Manage / Fix / Delete")
    if not choice:
        return

    selected = next((c for l, c in entries if l == choice), None)
    if not selected:
        return

    actions = [
        "Connect / Activate",
        "Reset to Auto DHCP (Fixes broken static LAN/DNS)",
        "Delete Profile",
    ]
    act = dmenu(actions, selected["name"])
    if not act:
        return

    if act == "Connect / Activate":
        res = run_cmd(["nmcli", "connection", "up", "uuid", selected["uuid"]], timeout=15.0)
        if res.returncode == 0:
            notify("Network", f"Activated '{selected['name']}'")
        else:
            notify("Network Error", res.stderr.strip() or res.stdout.strip() or "Activation failed", "critical")
    elif act.startswith("Reset to Auto DHCP"):
        mod = run_cmd(
            [
                "nmcli", "connection", "modify", "uuid", selected["uuid"],
                "ipv4.method", "auto",
                "ipv4.addresses", "",
                "ipv4.gateway", "",
                "ipv4.dns", "",
                "ipv4.ignore-auto-dns", "no",
                "ipv6.method", "auto",
                "connection.autoconnect", "yes",
            ],
            timeout=5.0,
        )
        if mod.returncode == 0:
            run_cmd(["nmcli", "connection", "up", "uuid", selected["uuid"]], timeout=12.0)
            notify("Network", f"Reset '{selected['name']}' to Auto DHCP")
        else:
            notify("Network Error", mod.stderr.strip() or "Failed to modify profile", "critical")
    elif act == "Delete Profile":
        del_res = run_cmd(["nmcli", "connection", "delete", "uuid", selected["uuid"]], timeout=5.0)
        if del_res.returncode == 0:
            notify("Network", f"Deleted profile '{selected['name']}'")
        else:
            notify("Network Error", del_res.stderr.strip() or "Failed to delete profile", "critical")

    signal_watch()


def connect_ethernet(eth: dict) -> None:
    dev = eth["device"]
    if eth["state"].startswith("connected"):
        act = dmenu(
            [f"Disconnect {dev}", "Manage / Fix LAN Profiles"],
            f"{dev}: {eth['connection']}",
        )
        if act.startswith("Disconnect"):
            run_cmd(["nmcli", "device", "disconnect", dev], timeout=5.0)
            notify("Ethernet", f"Disconnected {dev}")
        elif act.startswith("Manage"):
            manage_profiles_menu(get_network_state())
        signal_watch()
        return

    conns = [c for c in list_connections() if "ethernet" in c["type"]]
    res = run_cmd(["nmcli", "device", "connect", dev], timeout=12.0)
    if res.returncode == 0:
        notify("Ethernet", f"Connected {dev}")
    elif not conns:
        run_cmd(
            [
                "nmcli", "connection", "add",
                "type", "ethernet",
                "ifname", dev,
                "con-name", "Wired DHCP",
                "ipv4.method", "auto",
                "ipv6.method", "auto",
                "connection.autoconnect", "yes",
            ],
            timeout=5.0,
        )
        up = run_cmd(["nmcli", "connection", "up", "Wired DHCP"], timeout=12.0)
        if up.returncode == 0:
            notify("Ethernet", f"Connected {dev} (Wired DHCP)")
        else:
            notify("Ethernet Error", up.stderr.strip() or "Could not connect LAN", "critical")
    else:
        notify("Ethernet Error", res.stderr.strip() or "Check cable or manage saved LAN profiles", "critical")
    signal_watch()


def connect_wifi(ap: dict) -> None:
    ssid = ap["ssid"]
    saved_names = {c["name"] for c in list_connections() if "wireless" in c["type"]}

    if ap["in_use"]:
        act = dmenu(
            [f"Disconnect from {ssid}", f"Forget '{ssid}'", "Open Captive Portal Login"],
            ssid,
        )
        if act.startswith("Disconnect"):
            run_cmd(["nmcli", "connection", "down", "id", ssid], timeout=5.0)
            notify("Wi-Fi", f"Disconnected from {ssid}")
        elif act.startswith("Forget"):
            run_cmd(["nmcli", "connection", "delete", "id", ssid], timeout=5.0)
            notify("Wi-Fi", f"Forgot '{ssid}'")
        elif act.startswith("Open Captive Portal"):
            open_captive_portal()
        signal_watch()
        return

    if ssid in saved_names:
        notify("Wi-Fi", f"Connecting to {ssid}...")
        res = run_cmd(["nmcli", "connection", "up", "id", ssid], timeout=20.0)
        if res.returncode != 0:
            err = (res.stderr or res.stdout or "").strip()
            retry = dmenu(["Re-enter Password", "Forget Saved Profile", "Cancel"], f"Failed: {ssid}")
            if retry == "Forget Saved Profile":
                run_cmd(["nmcli", "connection", "delete", "id", ssid], timeout=5.0)
                notify("Wi-Fi", f"Forgot '{ssid}'")
                signal_watch()
                return
            if retry != "Re-enter Password":
                notify("Wi-Fi Error", err or f"Failed to connect to {ssid}", "critical")
                return
            run_cmd(["nmcli", "connection", "delete", "id", ssid], timeout=5.0)
        else:
            check = run_cmd(["nmcli", "networking", "connectivity", "check"], timeout=6.0)
            signal_watch()
            if check.stdout.strip().lower() == "portal":
                open_captive_portal()
            else:
                notify("Wi-Fi", f"Connected to {ssid}")
            return

    sec = ap["security"]
    is_open = not sec or sec == "--"
    if is_open:
        notify("Wi-Fi", f"Connecting to open network {ssid}...")
        res = run_cmd(["nmcli", "device", "wifi", "connect", ssid], timeout=20.0)
    else:
        pw = prompt_password(ssid)
        if pw is None:
            return
        if not pw and not shutil.which("zenity"):
            subprocess.run(["alacritty", "--title", f"Connect {ssid}", "-e", "nmcli", "--ask", "device", "wifi", "connect", ssid], check=False)
            signal_watch()
            return
        notify("Wi-Fi", f"Connecting to {ssid}...")
        res = run_cmd(["nmcli", "device", "wifi", "connect", ssid, "password", pw], timeout=20.0)

    if res.returncode == 0:
        check = run_cmd(["nmcli", "networking", "connectivity", "check"], timeout=6.0)
        signal_watch()
        if check.stdout.strip().lower() == "portal":
            open_captive_portal()
        else:
            notify("Wi-Fi", f"Connected to {ssid}")
    else:
        run_cmd(["nmcli", "connection", "delete", "id", ssid], timeout=3.0)
        err = (res.stderr or res.stdout or "").strip()
        notify("Wi-Fi Error", err or f"Could not connect to {ssid}", "critical")
        signal_watch()


def network_menu(rescan: bool = False) -> None:
    st = get_network_state()
    entries: list[tuple[str, str, dict | None]] = []

    if st["connectivity"] == "portal":
        entries.append(("󰖟  Captive Portal Detected — Open Sign-in Page", "portal", None))
    elif st["connectivity"] == "limited":
        entries.append(("󰖟  Limited Internet — Try Captive Portal Login", "portal", None))

    for e in st["ethernet"]:
        if e["state"].startswith("connected"):
            ip_str = ", ".join(e["ips"]) or "no IP"
            entries.append((f"{ICON_LAN}  LAN ({e['device']}): {e['connection']} ({ip_str})", "eth", e))
        elif e["carrier"]:
            entries.append((f"{ICON_LAN}  LAN ({e['device']}): Cable detected — Connect DHCP", "eth", e))
        else:
            entries.append((f"{ICON_LAN}  LAN ({e['device']}): Cable unplugged", "eth", e))

    if st["wifi_enabled"]:
        aps = scan_wifi(rescan=rescan)
        for ap in aps:
            w_icon = wifi_signal_icon(ap["signal"])
            sec_icon = ICON_OPEN if (not ap["security"] or ap["security"] == "--") else ICON_LOCK
            mark = "✓ " if ap["in_use"] else ""
            entries.append((f"{w_icon}  {mark}{ap['ssid']}  ({ap['signal']}% {sec_icon})", "wifi", ap))
        entries.append(("󰑐  Rescan Wi-Fi Networks", "rescan", None))
        entries.append((f"{ICON_WIFI_OFF}  Turn Wi-Fi Off", "wifi_off", None))
    else:
        entries.append((f"{WIFI_ICONS[4]}  Turn Wi-Fi On", "wifi_on", None))

    entries.append(("󰖟  Open Captive Portal Login (Browser)", "portal", None))
    entries.append(("󰑐  Re-check Internet & Refresh DNS", "recheck", None))
    entries.append(("󰛳  Manage / Delete Saved Profiles (LAN & Wi-Fi)", "profiles", None))
    entries.append(("󰆍  Open nmtui (Terminal UI)", "nmtui", None))

    dns_str = ", ".join(st["dns"]) if st["dns"] else "None"
    placeholder = f"Network ({st['connectivity']}) • DNS: {dns_str}"
    choice = dmenu([l for l, _, _ in entries], placeholder)
    if not choice:
        return

    for label, action, data in entries:
        if label != choice:
            continue
        if action == "portal":
            open_captive_portal()
        elif action == "eth" and data:
            connect_ethernet(data)
        elif action == "wifi" and data:
            connect_wifi(data)
        elif action == "rescan":
            network_menu(rescan=True)
            return
        elif action == "wifi_off":
            run_cmd(["nmcli", "radio", "wifi", "off"], timeout=3.0)
            notify("Wi-Fi", "Wi-Fi disabled")
            signal_watch()
        elif action == "wifi_on":
            run_cmd(["nmcli", "radio", "wifi", "on"], timeout=3.0)
            notify("Wi-Fi", "Wi-Fi enabled")
            signal_watch()
        elif action == "recheck":
            res = run_cmd(["nmcli", "networking", "connectivity", "check"], timeout=6.0)
            notify("Connectivity", f"State: {res.stdout.strip() or 'unknown'}")
            signal_watch()
        elif action == "profiles":
            manage_profiles_menu(st)
        elif action == "nmtui":
            subprocess.Popen(["alacritty", "--title", "Network Manager", "-e", "nmtui"], start_new_session=True)
        break


def main() -> None:
    arg = sys.argv[1] if len(sys.argv) > 1 else "--status"
    if arg == "--status":
        print(build_payload())
    elif arg == "--watch":
        watch_loop()
    elif arg == "--menu":
        network_menu(rescan=False)
    elif arg == "--rescan":
        network_menu(rescan=True)
    elif arg == "--portal":
        open_captive_portal()


if __name__ == "__main__":
    main()
