#!/usr/bin/env bash
# ============================================================================
#  USB link watchdog: when the computer stops taking data from the Pi, the UV
#  light goes off and the USB gadget is plugged in again.
#
#  Why: a transmission error on the bus can stall the link for good. The Pi, the
#  service, the carrier and the gadget state all still look fine, but ImSwitch
#  cannot reach the DMD any more, so it cannot switch the light off either (bench,
#  2026-12-10: four hours). Replugging the cable cures it, and so does this.
#
#  The test is a packet that needs no answer: usb0 counts it as sent only once
#  the computer has fetched it, whatever its address or firewall. Three checks
#  (about 15 s) without one is a lost link. No computer, or one that sleeps, is
#  not a fault: the light goes off, the gadget stays as it is.
# ============================================================================
set -u

SYS="${SYS:-/sys}"          # tests/test_usb_watchdog.py points these at fakes
PERIOD="${PERIOD:-5}"
GADGET="$SYS/kernel/config/usb_gadget/photondmd"
NET="$SYS/class/net/usb0"

read_file() { cat "$1" 2>/dev/null; }
udc() { ls "$SYS/class/udc" 2>/dev/null | head -1; }

link_state() {  # ok | stuck | none (no computer, or it sleeps)
    local port sent
    port="$SYS/class/udc/$(udc)"
    [ -e "$GADGET/UDC" ] || { echo none; return; }
    [ -n "$(read_file "$GADGET/UDC")" ] || { echo stuck; return; }  # a replug that failed half way
    if [ "$(read_file "$port/state")" != configured ] || [ "$(read_file "$NET/carrier")" != 1 ] \
       || [ "$(read_file "$port/device/gadget.0/suspended")" = 1 ]; then
        echo none
        return
    fi
    sent=$(read_file "$NET/statistics/tx_packets")
    ping -q -c 1 -W 1 -I usb0 224.0.0.1 >/dev/null 2>&1
    if [ "$(read_file "$NET/statistics/tx_packets")" != "$sent" ]; then echo ok; else echo stuck; fi
}

light_off() {
    # A DMD lit by an external laser (OS-SIM) has no UV light and stays on from boot.
    [ "${DMD_LIGHT_ON_START:-0}" = 1 ] && return
    echo "no data reaches the computer: UV light off"
    curl -s -m 5 -o /dev/null -X POST "http://127.0.0.1:${DMD_PORT:-8000}/api/light" -d '{"on": false}' \
        || echo "photondmd did not answer: the light may still be on"
}

replug() {
    echo "USB link up but stuck: plugging the gadget in again"
    echo > "$GADGET/UDC"
    sleep 2
    udc > "$GADGET/UDC"
    photondmd-usb-gadget   # sets the addresses again if they are gone
}

state='' n=0 wait=3 linked=''
while sleep "$PERIOD"; do
    last=$state
    state=$(link_state)
    if [ "$state" = "$last" ]; then n=$((n + 1)); else n=1; fi
    if [ "$state" = ok ]; then
        linked=1 wait=3
        continue
    fi
    # Once per lost link, and only after one that worked: a DMD used over WiFi with
    # no computer on the USB port keeps its light.
    if [ -n "$linked" ] && [ "$n" -ge 3 ]; then
        light_off
        linked=''
    fi
    if [ "$state" = stuck ] && [ "$n" -ge "$wait" ]; then
        replug
        # Still stuck after it: the fault is on the computer's side. Try ever less often.
        n=0
        [ "$wait" -ge 100 ] || wait=$((wait * 2))
    fi
done
