#!/usr/bin/env bash
# ============================================================================
#  openUC2 Photon Ultra DMD - system installer
#
#  Turns Raspberry Pi OS (Bookworm) on the Pi Zero 2 W of the Photon Ultra
#  bridge board into a DMD that ImSwitch drives over USB. Runs in two
#  contexts, doing the same thing:
#    * inside the qemu chroot of the GitHub Actions SD-image build
#    * on a live Pi:  sudo bash sd-image/install-photondmd.sh
#  Works offline when numpy, RPi.GPIO and smbus are installed already (apt is
#  only asked for what is missing). Idempotent: run it again to update.
#  Reboot afterwards: boot config, USB gadget and service start at boot.
# ============================================================================
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(dirname "$SCRIPT_DIR")"
APP_DIR=/opt/photondmd
BOOT_DIR=/boot/firmware
[ -d "$BOOT_DIR" ] || BOOT_DIR=/boot   # pre-Bookworm
HOSTNAME_NEW="${PHOTONDMD_HOSTNAME:-photondmd}"
export DEBIAN_FRONTEND=noninteractive

[ "$(id -u)" -eq 0 ] || { echo "run me with sudo"; exit 1; }

echo "==> Packages (apt only for what is missing)"
has_module() {  # find_spec, not import: RPi.GPIO refuses to import in a qemu chroot
    python3 -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('$1') is None)" \
        2>/dev/null
}
need=(); want=()
has_module numpy    || need+=(python3-numpy)
has_module RPi.GPIO || need+=(python3-rpi.gpio)
has_module smbus    || need+=(python3-smbus)
has_module PIL      || want+=(python3-pil)          # image uploads; raw frames need nothing
command -v dnsmasq      >/dev/null || want+=(dnsmasq-base)  # DHCP on the USB link
command -v avahi-daemon >/dev/null || want+=(avahi-daemon)  # photondmd.local
command -v i2cdetect    >/dev/null || want+=(i2c-tools)     # i2cdetect -y 8
if [ $(( ${#need[@]} + ${#want[@]} )) -gt 0 ]; then
    if apt-get update && apt-get install -y --no-install-recommends "${need[@]}" "${want[@]}"; then
        :
    elif [ ${#need[@]} -gt 0 ]; then
        echo "!! required packages missing and apt failed (no internet?): ${need[*]}"
        exit 1
    else
        echo "!! optional packages not installed (offline?): ${want[*]}"
    fi
fi

echo "==> photondmd -> $APP_DIR"
mkdir -p "$APP_DIR"
rm -rf "$APP_DIR/photondmd"
cp -r "$REPO_ROOT/photondmd" "$APP_DIR/"
find "$APP_DIR" -name __pycache__ -prune -exec rm -rf {} +
[ -f "$BOOT_DIR/photondmd.env" ] || cp "$SCRIPT_DIR/photondmd.env" "$BOOT_DIR/photondmd.env"

echo "==> Boot configuration: DPI 1280x720@60 to the DLPC1438, software I2C, USB gadget"
CONFIG_TXT="$BOOT_DIR/config.txt"
append_once() {  # append_once <file> <line>
    grep -qxF "$2" "$1" 2>/dev/null || echo "$2" >> "$1"
}
# Hardware I2C/SPI/I2S sit on DPI pins (GPIO 2/3 are the sync lines).
sed -i -E 's/^(dtparam=(i2c_arm|spi|i2s)=on)/#\1/' "$CONFIG_TXT"
# A bare dwc2 (otg) line from an older setup; peripheral mode is added below.
sed -i '/^dtoverlay=dwc2$/d' "$CONFIG_TXT"
MARK="# --- openUC2 Photon Ultra DMD (photondmd) ---"
grep -qxF "$MARK" "$CONFIG_TXT" || printf '\n[all]\n%s\n' "$MARK" >> "$CONFIG_TXT"
append_once "$CONFIG_TXT" "dtoverlay=dwc2,dr_mode=peripheral"
if grep -q "^dtoverlay=vc4-kms-dpi-generic" "$CONFIG_TXT"; then
    echo "    keeping the DPI timing already in config.txt:"
    grep -A2 "^dtoverlay=vc4-kms-dpi-generic" "$CONFIG_TXT" | sed 's/^/      /'
else  # 74.25 MHz, 1650x750 total = 60 Hz
    cat >> "$CONFIG_TXT" <<'DPI'
dtoverlay=vc4-kms-dpi-generic,hactive=1280,hfp=110,hsync=40,hbp=220
dtparam=vactive=720,vfp=5,vsync=5,vbp=20
dtparam=clock-frequency=74250000,rgb888,pixclk-invert
DPI
fi
append_once "$CONFIG_TXT" "dtoverlay=i2c-gpio,i2c_gpio_sda=17,i2c_gpio_scl=18,bus=8"
append_once "$CONFIG_TXT" "disable_splash=1"
# /dev/i2c-8 (the DLPC1438) only exists with i2c-dev loaded. Not raspi-config's
# "enable I2C": that also puts the hardware I2C on GPIO 2/3, the DPI sync lines.
install -d /etc/modules-load.d
echo i2c-dev > /etc/modules-load.d/photondmd.conf

CMDLINE="$BOOT_DIR/cmdline.txt"
cmdline_add() {  # cmdline_add <word>: once, on the single line of cmdline.txt
    grep -qE "(^| )$1( |\$)" "$CMDLINE" || sed -i "1 s|\$| $1|" "$CMDLINE"
}
if [ -f "$CMDLINE" ]; then
    # The legacy g_ether gadget would hold the USB port; the configfs gadget replaces it.
    sed -i -E '1 s/(modules[-_]load=[^ ]*),g_ether/\1/; 1 s/modules[-_]load=g_ether,/modules-load=/' "$CMDLINE"
    grep -qE "modules[-_]load=([^ ]*,)?dwc2" "$CMDLINE" || cmdline_add "modules-load=dwc2"
    # 32 bpp framebuffer (the pattern is the red byte), HDMI off so /dev/fb0 is
    # always the DMD, and no console text, cursor, logo or blanking on it. The
    # console goes to tty3, a terminal that is never shown, not away: serial0 does
    # not exist on a Zero 2 W, and without any console the initramfs cannot start
    # the system (kernel panic at every boot).
    sed -i -E '1 s/(^| )console=tty[01]( |$)/\1console=tty3\2/' "$CMDLINE"
    # The bpp needs a resolution with it: the kernel rejects a bare video=DPI-1:-32
    # and the framebuffer stays at 16 bpp (5-bit grey).
    sed -i -E '1 s/(^| )video=DPI-1:[^ ]*/\1video=DPI-1:1280x720-32/' "$CMDLINE"
    for word in console=tty3 video=DPI-1:1280x720-32 video=HDMI-A-1:d consoleblank=0 \
                vt.global_cursor_default=0 logo.nologo; do
        cmdline_add "$word"
    done
fi

echo "==> USB network: ${HOSTNAME_NEW} at 192.168.9.2 (and 169.254.9.2)"
install -m 0755 "$SCRIPT_DIR/usb-gadget.sh" /usr/local/sbin/photondmd-usb-gadget
[ -f "$BOOT_DIR/usb-gadget.txt" ] || cp "$SCRIPT_DIR/usb-gadget.txt.example" "$BOOT_DIR/usb-gadget.txt.example"
# usb0 belongs to the gadget script; two managers on one interface fight.
install -d /etc/NetworkManager/conf.d
cat > /etc/NetworkManager/conf.d/99-photondmd-unmanaged-usb0.conf <<'NMCONF'
[keyfile]
unmanaged-devices=interface-name:usb0
NMCONF
# Its own dnsmasq instance (photondmd-dhcp.service), not the dnsmasq service:
# Raspberry Pi OS ships only dnsmasq-base (the program, for NetworkManager).
if command -v dnsmasq >/dev/null; then
    cat > /etc/photondmd-dhcp.conf <<'DNSMASQ'
# DHCP for the USB link only: never on another interface, no default route and
# no DNS server, or the computer would try to reach the internet through the Pi.
interface=usb0
# bind-dynamic: usb0 only exists once the gadget binds.
bind-dynamic
except-interface=lo
port=0
dhcp-authoritative
dhcp-range=192.168.9.10,192.168.9.20,255.255.255.0,12h
dhcp-option=3
dhcp-option=6
DNSMASQ
    install -m 0644 "$SCRIPT_DIR/systemd/photondmd-dhcp.service" /etc/systemd/system/
    systemctl enable photondmd-dhcp.service
else
    echo "!! no dnsmasq: the computer gets no DHCP address on the USB link and falls"
    echo "   back to link-local; reach the DMD at 169.254.9.2 or ${HOSTNAME_NEW}.local"
fi

echo "==> systemd services"
install -m 0755 "$SCRIPT_DIR/usb-watchdog.sh" /usr/local/sbin/photondmd-usb-watchdog
cp "$SCRIPT_DIR/systemd/photondmd.service" "$SCRIPT_DIR/systemd/photondmd-usb-gadget.service" \
   "$SCRIPT_DIR/systemd/photondmd-usb-watchdog.service" /etc/systemd/system/
# The Pi's hardware watchdog (15 s is its maximum): a frozen Pi restarts by itself.
install -d /etc/systemd/system.conf.d
printf '[Manager]\nRuntimeWatchdogSec=15\n' > /etc/systemd/system.conf.d/photondmd.conf
systemctl daemon-reload 2>/dev/null || true
systemctl enable photondmd.service photondmd-usb-gadget.service photondmd-usb-watchdog.service
# tty1 is the DMD: a login prompt there would be projected with the pattern.
systemctl mask getty@tty1.service 2>/dev/null || true
# With no network configured these block the boot for their full timeout.
for unit in NetworkManager-wait-online.service systemd-networkd-wait-online.service; do
    systemctl disable "$unit" 2>/dev/null || true
    systemctl mask "$unit" 2>/dev/null || true
done

echo "==> Hostname / mDNS: ${HOSTNAME_NEW}.local"
echo "$HOSTNAME_NEW" > /etc/hostname
if grep -q '^127\.0\.1\.1' /etc/hosts; then
    sed -i "s/^127\.0\.1\.1.*/127.0.1.1\t${HOSTNAME_NEW}/" /etc/hosts
else
    printf '127.0.1.1\t%s\n' "$HOSTNAME_NEW" >> /etc/hosts
fi
systemctl enable avahi-daemon 2>/dev/null || true

echo "==> SD card: cap the journal; SSH on"
install -d /etc/systemd/journald.conf.d
printf '[Journal]\nSystemMaxUse=32M\n' > /etc/systemd/journald.conf.d/photondmd.conf
systemctl enable ssh 2>/dev/null || true
# Bookworm's first-boot wizard asks for a user on tty1 (now masked) and would
# never finish; only switch it off once a user exists.
if [ -n "$(ls -A /home 2>/dev/null)" ]; then
    systemctl disable userconfig.service 2>/dev/null || true
    systemctl mask userconfig.service 2>/dev/null || true
    rm -f /etc/systemd/system/getty@tty1.service.d/autologin-userconf.conf
    # Its banner says SSH may not work until a user is set up.
    rm -f /etc/ssh/sshd_config.d/rename_user.conf
fi

# An older DMD server would hold port 8000, the framebuffer and the I2C bus
# (a running photondmd, when updating, is fine).
own="pid=$(systemctl show -p MainPID --value photondmd.service 2>/dev/null || true),"
other=$(ss -ltnp 2>/dev/null | grep ':8000 ' | grep -vF "$own" || true)
if [ -n "$other" ]; then
    echo "!! port 8000 is in use now: stop and disable that server before rebooting:"
    echo "$other" | sed 's/^/     /'
fi

echo "==> Done. Reboot, plug the computer into the USB port (not PWR IN) and open"
echo "    http://192.168.9.2:8000/  or  http://${HOSTNAME_NEW}.local:8000/"
