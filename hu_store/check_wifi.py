"""Exercise the installed Wi-Fi worker with two simulated radios and an isolated AP."""
import argparse
from datetime import datetime, timezone
import hashlib
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest.mock import patch
from types import SimpleNamespace
import re

HERE = Path(__file__).resolve().parent


def prepare_wifi_test(temp, emulator, hosts=(), password="aaaaaaaa"):
    """Create the two-radio WPA2 test network shared with the live release test."""
    from wlan_modules import stage
    from kernel_modules import VERSION, stage_package
    from build import arm_compiler
    work = emulator / "build/android-auto"
    seed = temp/"seed"
    seed.mkdir()
    name = f"linux-modules-{VERSION}-arm64.deb"
    (temp/name).symlink_to(work/name)
    stage(temp, seed, work/"verified-radio-modules")
    stage_package(temp, seed, "linux-modules", {"x_tables.ko", "ip_tables.ko", "iptable_filter.ko", "xt_tcpudp.ko"})
    subprocess.run([*arm_compiler(), HERE/"test_dns.c", "-o",seed/"test-dns"],check=True)
    subprocess.run(["openssl","req","-x509","-newkey","rsa:2048","-nodes","-days","2",
                    "-subj","/CN=api.github.com","-addext","subjectAltName=" + ",".join("DNS:" + h for h in ("api.github.com", "github.com", "example.org", *hosts)),
                    "-keyout",seed/"lab.key","-out",seed/"lab.crt"],check=True,stderr=subprocess.DEVNULL)
    key = hashlib.pbkdf2_hmac("sha1", password.encode(), b"StoreLab", 4096,32).hex()
    (seed/"zen").write_bytes(b"HTTP/1.0 200 OK\r\nContent-Length: 2\r\n\r\nOK")
    (seed/"psk").write_text(key+"\n")
    (seed/"ap.conf").write_text("interface=wlan1\ndriver=nl80211\nssid=StoreLab\nhw_mode=g\nchannel=1\n"
                                f"wpa=2\nwpa_key_mgmt=WPA-PSK\nrsn_pairwise=CCMP\nwpa_passphrase={password}\n")
    (seed/"dhcp.conf").write_text("interface wlan1\nstart 192.0.2.20\nend 192.0.2.21\n"
                "option subnet 255.255.255.0\noption router 192.0.2.1\noption dns 198.51.100.10\n"
                "lease_file /tmp/store-leases\npidfile /tmp/store-dhcp.pid\n")
    return seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--emulator", type=Path, default=HERE.parents[1] / "EntryEvo-Emulator")
    parser.add_argument("--menu", action="store_true", help="also connect and check HTTPS with the iDrive controller")
    parser.add_argument("--github", action="store_true",
                        help="also test the public GitHub API via a QEMU outbound network")
    parser.add_argument("--store-download", action="store_true",
                        help="exercise Store release downloads over the simulated home WLAN with TLS and a redirect")
    parser.add_argument("--store-assets", type=Path,
                        help="also stage a complete signed release from this directory over the simulated HTTPS connection")
    args = parser.parse_args()
    emulator = args.emulator.resolve()
    sys.path[:0] = [str(emulator), str(emulator/"android_auto"), str(emulator/"android_auto/tests")]
    import product_vm
    output = args.output.resolve()
    output.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=output) as directory:
        temp = Path(directory)
        seed = prepare_wifi_test(temp, emulator, password='NNNNNNNN' if args.menu else 'aaaaaaaa')
        script = output/"commands"
        clock = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")
        wifi_commands = (HERE/"wifi-test.cmds").read_text()
        if args.store_download or args.store_assets:
            release = seed/"release"
            release.mkdir()
            assets = seed/"asset"
            assets.mkdir()
            version = "1.0.1"
            payloads = {"VERSION": b"1.0.1\n"}
            stage = ""
            if args.store_assets:
                from store_release import FILES, version_number
                payloads = {name: (args.store_assets/name).read_bytes()
                            for name in (*FILES, "MANIFEST", "MANIFEST.sig")}
                if (args.store_assets/"RELEASE_NOTES.txt").is_file():
                    payloads["RELEASE_NOTES.txt"] = (args.store_assets/"RELEASE_NOTES.txt").read_bytes()
                version = version_number(payloads["VERSION"].decode("ascii").strip())
                stage = ("\n/opt/mini-extensions/access.sh stage && "
                         f'test "$(cat /opt/entry-store/slots/B/VERSION)" = {version} && '
                         'test "$(cat /opt/entry-store/pending)" = "A B" && '
                         'test "$(readlink /opt/entry-store/current)" = slots/A')
            for name, data in payloads.items():
                (release/name).write_bytes(
                    f"HTTP/1.0 302 Found\r\nLocation: https://api.github.com/asset/{name}\r\n"
                    "Content-Length: 0\r\n\r\n".encode("ascii"))
                header = f"HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n".encode("ascii")
                (assets/name).write_bytes(header + data)
            tls_setup = "mount --bind /export/lab.crt /opt/mini-extensions/store-ca.pem"
            # A VERSION-only fixture exercises transport. A signed release also exercises the updater.
            download = ('/opt/mini-extensions/access.sh hop api.github.com '
                        'https://api.github.com/asset/VERSION /tmp/release-version')
            wifi_commands = wifi_commands.replace(tls_setup, (
                "echo https://api.github.com/release > /opt/entry-store/release-url\n"
                + "if " + download + "; then false; else true; fi\n" + tls_setup + "\n"
                + download + f' && test "$(cat /tmp/release-version)" = {version}'
                + ("\n/opt/mini-extensions/access.sh check" if args.store_assets else "") + stage))
        script.write_text(f"date -u -s '{clock}'\n" + wifi_commands)
        if args.menu:
            setup = (emulator/"android_auto/hmi.cmds").read_text().split("#screenshot")[0]
            press = "lab_knob_press\n#sleep 4\n"
            down = "lab_knob_turn -1\n#sleep 1\n"
            up = "lab_knob_turn 1\n#sleep 1\n"
            message = "/run/mini-extensions/message"
            def wait_message(pattern):
                return (f"for i in $(seq 1 35); do grep -q '{pattern}' {message} && break; sleep 1; done; "
                        f"grep -q '{pattern}' {message}\n")
            def wait_state(sid):
                pattern = f"recording state {sid} for app"
                return (f"for i in $(seq 1 30); do grep -aq '{pattern}' /run/dlt-receive.log "
                        f"&& break; sleep 1; done; grep -aq '{pattern}' /run/dlt-receive.log\n#sleep 2\n")
            # The first press can start the plugin before its menu callback is registered.
            open_apps = ("for attempt in 1 2 3; do lab_knob_press; for i in $(seq 1 9); do "
                         "grep -aq 'recording state 10 for app' /run/dlt-receive.log && break 2; "
                         "sleep 1; done; done\n" + wait_state(10))
            with script.open("a") as controls:
                controls.write('"$w" auto-on "$hex" && rm -f "$run/paused"\n' + setup +
                               'for i in $(seq 1 40); do test -s "$run/lease" && break; sleep 1; done; '
                               'test "$(cat "$run/current")" = "$hex" && test -s "$run/lease"\n' +
                               '"$w" forget "$hex"\nlab_hardkey_press MEDIA\n#sleep 3\nlab_knob_init\n' +
                               down*3 + open_apps + press + wait_state(11) + "#screenshot\n" + press +
                               wait_message("Suche abgeschlossen") + "#sleep 2\n#screenshot\n" +
                               press + wait_state(13) + down + press + wait_state(14) + "#screenshot\n" +
                               ("lab_knob_press\n#sleep 0.8\n"*8) + "#screenshot\nlab_knob_turn 14\n#sleep 2\nlab_knob_turn 1\n#sleep 2\n#screenshot\n" + press + "#screenshot\n" +
                               down + press + "#screenshot\n" + press + up*2 + press +
                               wait_message("^Verbunden$") + 'cmp "$prefs/$hex" /export/psk\n' + "#sleep 3\n#screenshot\n" +
                               down*3 + press + wait_message("Heim-WLAN erreichbar") +
                               "#sleep 3\n#screenshot\nlab_knob_turn 1\n#sleep 1\n" + press +
                               wait_message("deaktiviert") + "test ! -e /sys/class/net/minihome\n" +
                               down*2 + press + press + down + press + wait_message("Automatisch verbinden: ein") +
                               'test -f "$prefs/auto/$hex"\n' + press + wait_message("Automatisch verbinden: aus") +
                               'test ! -e "$prefs/auto/$hex"\n' + down + press + down + press +
                               wait_message("WLAN gel") + 'test ! -e "$prefs/$hex"\n')
        if args.github:
            with script.open("a") as controls:
                if args.menu:
                    controls.write('"$w" connect "$hex" </export/psk && "$w" off\n')
                controls.write((HERE/"wifi-github.cmds").read_text())
        cfg = SimpleNamespace(commands=script,probe=False,display="none",width=1280,height=480)
        disk = temp/"test.ext4"
        subprocess.run(["cp","-c",args.image.resolve(),disk],check=True)
        run_commands = product_vm.run_commands
        def run_network_check(command, *params):
            command = list(command)
            network = command.index("-nic") + 1
            if command[network] != "none":
                raise ValueError("Expected an isolated baseline VM")
            if args.github:
                command[network] = "user,model=virtio-net-pci"
            return run_commands(command, *params)
        with patch.object(product_vm, "run_commands", run_network_check):
            product_vm.run(cfg,run_dir=output,seed_dir=seed,persistent_image=disk)
    log=(output/"shell-run.log").read_text()
    statuses=re.findall(r"^__LAB_DONE_\d+__ status=(\d+)$",log,re.M)
    if statuses != ["0"]*len([l for l in script.read_text().splitlines() if l and not l.startswith("#")]):
        raise RuntimeError(f"Failed guest checks. See {output/'shell-run.log'}")
    print("PASS: WPA2, DHCP, scoped DNS and TLS, reconnect, teardown")


if __name__ == "__main__":
    main()
