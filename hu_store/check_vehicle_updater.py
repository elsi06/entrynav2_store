"""Exercise the 0.2.0 hardware retrofit on a private read-only emulator disk."""
import argparse
import datetime
from pathlib import Path
import shutil,subprocess,sys,tarfile
from types import SimpleNamespace
parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("baseline_image", type=Path)
parser.add_argument("baseline_kit", type=Path)
parser.add_argument("retrofit_kit", type=Path)
parser.add_argument("plugin", type=Path)
parser.add_argument("output", type=Path)
parser.add_argument("--emulator", type=Path, default=Path(__file__).resolve().parents[2] / "EntryEvo-Emulator")
args = parser.parse_args()
work = Path(__file__).resolve().parents[1]
emu = args.emulator.resolve()
sys.path[:0] = [str(emu), str(emu/"android_auto"), str(emu/"android_auto/tests")]
from check_wifi import prepare_wifi_test
from store_release import package
import product_vm
out=args.output.resolve()
out.mkdir()
seed=prepare_wifi_test(out,emu,['raw.githubusercontent.com'])
key=out/'lab-signing.pem'
subprocess.run(['openssl','genpkey','-algorithm','RSA','-pkeyopt','rsa_keygen_bits:2048','-out',key],check=True,stderr=subprocess.DEVNULL)
subprocess.run(['openssl','pkey','-in',key,'-pubout','-out',seed/'lab-signing.pub'],check=True)
for archive in [args.retrofit_kit,args.baseline_kit]:
    with tarfile.open(archive) as f: f.extractall(seed,filter='data')
bad=out/'badplugin'
shutil.copytree(args.plugin,bad)
(bad/'libMiniExtensions.so').write_bytes(b'invalid emulator fixture')
for plugin,ver,dir in [(args.plugin,'0.2.1','good'),(bad,'0.2.2','bad')]:
    package(plugin,out/dir,ver,key)
    (seed/dir).mkdir()
    for f in (out/dir).iterdir():
        data=f.read_bytes()
        (seed/dir/f.name).write_bytes(f'HTTP/1.0 200 OK\r\nContent-Length: {len(data)}\r\n\r\n'.encode()+data)
disk=out/'guest.ext4'
subprocess.run(['cp','-c',args.baseline_image,disk],check=True)
setup=(emu/'android_auto/hmi.cmds').read_text().split('#screenshot')[0]
wifi=(work/'hu_store/wifi-test.cmds').read_text().split('ip route show proto')[0]
# This test specifically boots a historical installer with its original routing hook.
wifi=wifi.replace('test "$(cat /run/mini-extensions/store-gateway)" = 192.0.2.1',
                  'ip route get 198.51.100.10 from "$(cat /run/mini-extensions/lease)" | grep -q minihome')
wifi="\n".join(line for line in wifi.split("\n") if not line.startswith("iptables -A OUTPUT"))
clock=datetime.datetime.now(datetime.timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
cmd=f"date -u -s '{clock}'\n"+'''root=/opt/entry-store; state=/var/local/data/entry-store/updater; runner=$root/store-update.sh
mv -f /opt/hmi/bin/store-original/HmiMain3D /opt/hmi/bin/HmiMain3D
mv /opt/mini-extensions /opt/fixture-wifi && mv "$root" /opt/fixture-store
cp -a /export/entrynav2-store/payload "$root" && cp /export/entrynav2-store/SHA256SUMS "$root/.first-install-sums" && ln -s slots/A "$root/current" && ln -s "$root/wifi" /opt/mini-extensions
cp -a /opt/fixture-wifi/peer /opt/fixture-wifi/emulator-bin "$root/wifi"
mkdir /export/var-local && cp -a /var/local/. /export/var-local && mount --bind /export/var-local /var/local && mount -o remount,bind,rw,nosuid,nodev,noexec /var/local && mkdir -p /var/local/data/entry-store
awk '$2=="/var/local" && $4~/noexec/{found=1} END{exit !found}' /proc/mounts
cmp /export/entrynav2-store/payload/slots/A/libMiniExtensions.so "$root/current/libMiniExtensions.so"
mkdir -p /export/elsi06/entrynav2_store && ln -s /export/good /export/elsi06/entrynav2_store/beta-channel
mount --bind /export/lab-signing.pub "$root/release.pem"
sed -e 's/^MostPlugin=.*/MostPlugin=dummyplugin/' -e 's|^#LogFiles=.*|LogFiles=/dev/stdout|' /usr/local/etc/vmostd.conf > /tmp/lab-vmost.conf && mount --bind /tmp/lab-vmost.conf /usr/local/etc/vmostd.conf
dbus-uuidgen >/tmp/lab-machine-id && mount --bind /tmp/lab-machine-id /etc/machine-id
mkdir -p /export/volatile && cp -a /var/volatile/. /export/volatile && mount --bind /export/volatile /var/volatile
cd /tmp; mount -o remount,ro / && awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts
sh /export/entry-store-updater/install.sh check && sh /export/entry-store-updater/install.sh install && sh /export/entry-store-updater/install.sh install
awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts && cmp /export/entry-store-updater/hmi.conf /etc/systemd/system/HmiMain3D.service.d/50-entry-store.conf
'''+wifi+'''
"$runner" check && test "$(cat /run/entry-store-available)" = 0.2.1
"$runner" stage && test "$(cat "$state/pending")" = 'A B' && test "$(cat "$root/current/VERSION")" = 0.2.0
"$runner" prepare-vehicle && test "$(cat "$state/trial")" = 'A B' && test "$(cat "$root/current/VERSION")" = 0.2.1
awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts
'''+setup.replace('lab_start_hmi\n','lab_start_hmi\n#sleep 12\ntail -n 3 /run/hmi.log /run/vmostd.log /run/persistence.log\n')+'''
lab_hardkey_press MEDIA
#sleep 3
lab_knob_init
lab_knob_turn -1
#sleep 1
lab_knob_turn -1
#sleep 1
lab_knob_turn -1
#sleep 3
lab_knob_press
#sleep 5
test ! -e "$state/trial" && grep -lF "$root/slots/B/libMiniExtensions.so" /proc/[0-9]*/maps 2>/dev/null | head -n 1
rm /export/elsi06/entrynav2_store/beta-channel && ln -s /export/bad /export/elsi06/entrynav2_store/beta-channel
"$runner" stage && test "$(cat "$state/pending")" = 'B A'
"$runner" prepare-vehicle && test "$(cat "$root/current/VERSION")" = 0.2.2 && test -f "$state/trial"
"$runner" prepare-vehicle && test "$(cat "$root/current/VERSION")" = 0.2.1 && test ! -e "$state/trial"
cat /run/entry-store-boot.log && awk '$2=="/" && $3=="ext4" && $4~/^ro,/{ok=1} END{exit !ok}' /proc/mounts
'''
script=out/'commands'
script.write_text(cmd)
opts=SimpleNamespace(commands=script,probe=False,width=1280,height=480,display='none')
product_vm.run(opts,run_dir=out,seed_dir=seed,persistent_image=disk)
import re
log=(out/'shell-run.log').read_text(errors='replace')
codes=dict(re.findall(r'^__LAB_DONE_(\d+)__ status=(\d+)$',log,re.M))
fail=[(i,cmd) for i,cmd in enumerate(script.read_text().splitlines(),1) if cmd and not cmd.startswith('#') and codes.get(str(i))!='0']
if fail: raise SystemExit(fail)
print('PASS migration, read-only signed update, HMI confirmation and next-start rollback')
