#!/usr/bin/env bash
# ============================================================================
#  USB gadget bring-up: the DMD's Pi appears as a network adapter on the
#  computer plugged into its USB data port (the one marked USB, not PWR IN).
#
#  Same scheme as the openUC2 Pi focus sensor, own subnet so both can sit on
#  one computer:
#
#  * CDC-ECM by default: driverless on macOS and Linux. Windows needs
#    `mode=rndis` (or `ncm` on Windows 11) in /boot/firmware/usb-gadget.txt.
#  * MAC addresses from the CPU serial, so the computer sees the same adapter
#    on every boot instead of a new en5, en6, en7 ...
#  * The Pi is 192.168.9.2/24 (dnsmasq hands the computer .10-.20, no route,
#    no DNS) and 169.254.9.2/16, so a computer that only self-assigns a
#    link-local address still reaches it. photondmd.local works over both.
#  * The address is set here; NetworkManager is told to leave usb0 alone.
# ============================================================================
set -uo pipefail

GADGET=/sys/kernel/config/usb_gadget/photondmd
USB0_ADDR="${USB0_ADDR:-192.168.9.2}"
USB0_MASK="${USB0_MASK:-24}"
USB0_LINKLOCAL="${USB0_LINKLOCAL:-169.254.9.2}"

BOOT=/boot/firmware
[ -d "$BOOT" ] || BOOT=/boot

MODE=ecm
if [ -f "$BOOT/usb-gadget.txt" ]; then
    want=$(tr -d '\r' < "$BOOT/usb-gadget.txt" \
           | sed -n 's/^[[:space:]]*mode[[:space:]]*=[[:space:]]*\([a-zA-Z]*\).*/\1/p' \
           | tail -1 | tr 'A-Z' 'a-z')
    case "$want" in ecm|ncm|rndis|eem) MODE="$want" ;; esac
fi

# Last 6 hex digits of the CPU serial: unique per board, stable across boots.
SERIAL=$(sed -n 's/^Serial[[:space:]]*:[[:space:]]*//p' /proc/cpuinfo | tail -1)
SERIAL=${SERIAL: -6}
SERIAL=${SERIAL:-000002}
# 02: locally administered, unicast. 0x33/0x44 keep them apart from the focus sensor.
HOST_MAC="02:1a:33:${SERIAL:0:2}:${SERIAL:2:2}:${SERIAL:4:2}"
DEV_MAC="02:1a:44:${SERIAL:0:2}:${SERIAL:2:2}:${SERIAL:4:2}"

# The legacy g_ether gadget (modules-load=dwc2,g_ether) would hold the port.
modprobe -r g_ether 2>/dev/null || true
modprobe libcomposite || { echo "libcomposite unavailable"; exit 1; }
mountpoint -q /sys/kernel/config || mount -t configfs none /sys/kernel/config

if [ ! -d "$GADGET" ]; then
    mkdir -p "$GADGET"
    cd "$GADGET" || exit 1
    echo 0x1d6b > idVendor          # Linux Foundation
    echo 0x0104 > idProduct         # Multifunction composite gadget
    echo 0x0100 > bcdDevice
    echo 0x0200 > bcdUSB

    mkdir -p strings/0x409
    echo "openUC2"                 > strings/0x409/manufacturer
    echo "Photon Ultra DMD"        > strings/0x409/product
    echo "${SERIAL}"               > strings/0x409/serialnumber

    mkdir -p configs/c.1/strings/0x409
    echo "Ethernet (${MODE})"      > configs/c.1/strings/0x409/configuration
    echo 250                       > configs/c.1/MaxPower

    if ! mkdir -p "functions/${MODE}.usb0" 2>/dev/null; then
        echo "function ${MODE} unavailable, falling back to ecm"
        MODE=ecm
        mkdir -p functions/ecm.usb0
    fi
    echo "$HOST_MAC" > "functions/${MODE}.usb0/host_addr" 2>/dev/null || true
    echo "$DEV_MAC"  > "functions/${MODE}.usb0/dev_addr"  2>/dev/null || true
    ln -sf "functions/${MODE}.usb0" configs/c.1/

    UDC=$(ls /sys/class/udc 2>/dev/null | head -1)
    if [ -z "$UDC" ]; then
        echo "no USB device controller: is dtoverlay=dwc2 set and the cable in the USB port?"
        exit 1
    fi
    echo "$UDC" > UDC || { echo "could not bind gadget to $UDC"; exit 1; }
    echo "gadget up: ${MODE}, dev ${DEV_MAC}, host ${HOST_MAC}, udc ${UDC}"
fi

# The interface appears a moment after the gadget binds.
for _ in $(seq 1 40); do
    ip link show usb0 >/dev/null 2>&1 && break
    sleep 0.25
done
if ! ip link show usb0 >/dev/null 2>&1; then
    echo "usb0 never appeared"
    exit 1
fi

ip link set usb0 up
ip -4 addr show usb0 | grep -q " ${USB0_ADDR}/" \
    || ip addr add "${USB0_ADDR}/${USB0_MASK}" dev usb0
ip -4 addr show usb0 | grep -q " ${USB0_LINKLOCAL}/" \
    || ip addr add "${USB0_LINKLOCAL}/16" dev usb0
echo "usb0 up at ${USB0_ADDR}/${USB0_MASK} and ${USB0_LINKLOCAL}/16"
