"""sd-image/usb-watchdog.sh against a fake /sys: a stuck link is replugged with the light
off, a missing computer only switches the light off, a working link is left alone."""
import os
import subprocess
import time
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "sd-image" / "usb-watchdog.sh"


class Pi:
    """The files and commands the script uses, and the script running on them."""

    def __init__(self, root):
        self.port = root / "sys/class/udc/3f980000.usb"
        self.net = root / "sys/class/net/usb0"
        self.calls = root / "calls"
        self.hears = root / "hears"  # exists: the computer fetches the Pi's packets
        gadget = root / "sys/kernel/config/usb_gadget/photondmd"
        sent = self.net / "statistics/tx_packets"
        for d in (self.port / "device/gadget.0", sent.parent, gadget, root / "bin"):
            d.mkdir(parents=True)
        for path, text in ((self.port / "state", "configured\n"), (sent, "7\n"),
                           (self.port / "device/gadget.0/suspended", "0\n"),
                           (self.net / "carrier", "1\n"), (gadget / "UDC", "3f980000.usb\n"),
                           (self.calls, ""), (self.hears, "")):
            path.write_text(text)
        for name, body in (
                ("ping", f"[ -e {self.hears} ] && echo $(($(cat {sent}) + 1)) > {sent}"),
                ("curl", f'echo "curl $*" >> {self.calls}'),
                ("photondmd-usb-gadget", f'echo "replug $(cat {gadget}/UDC)" >> {self.calls}')):
            (root / "bin" / name).write_text(f"#!/bin/bash\n{body}\n")
            (root / "bin" / name).chmod(0o755)
        self.env = {"PATH": f"{root / 'bin'}:{os.environ['PATH']}", "SYS": str(root / "sys"),
                    "PERIOD": "0.05"}
        self.proc = None

    def run(self, **env):
        self.proc = subprocess.Popen(["bash", str(SCRIPT)], env={**self.env, **env})
        time.sleep(1.5)

    def done(self, until=""):
        """What the script has called, after ``until`` shows up in it (or 10 s)."""
        end = time.monotonic() + (10 if until else 1.5)
        while time.monotonic() < end and not (until and until in self.calls.read_text()):
            time.sleep(0.05)
        return [line.split()[0] for line in self.calls.read_text().splitlines()]


@pytest.fixture
def pi(tmp_path):
    p = Pi(tmp_path)
    yield p
    p.proc.kill()
    p.proc.wait()


def test_working_link_is_left_alone(pi):
    pi.run()
    assert pi.done() == []


def test_stuck_link_light_off_then_replug(pi):
    pi.run()
    pi.hears.unlink()
    assert pi.done(until="replug 3f980000.usb") == ["curl", "replug"]
    assert '/api/light -d {"on": false}' in pi.calls.read_text()


def test_no_computer_any_more_light_off_once(pi):
    pi.run()
    (pi.net / "carrier").write_text("0\n")
    assert pi.done() == ["curl"]


def test_never_a_computer_keeps_the_light(pi):  # driven over WiFi
    (pi.port / "state").write_text("not attached\n")
    pi.run()
    assert pi.done() == []


def test_external_laser_keeps_the_light(pi):
    pi.run(DMD_LIGHT_ON_START="1")
    pi.hears.unlink()
    assert pi.done(until="replug") == ["replug"]
