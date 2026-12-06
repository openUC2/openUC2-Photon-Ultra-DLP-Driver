"""python3 -m photondmd [--mock] [--port 8000]

Settings come from the environment; the SD image loads them from
/boot/firmware/photondmd.env (editable with the card in any laptop):

  DMD_PORT=8000              HTTP port
  DMD_PWM=50                 UV LED PWM after start (0..1023)
  DMD_PWM_MAX=1023           cap for every PWM request
  DMD_LIGHT_ON_START=0       1: expose continuously from boot (DMD lit by an
                             external laser that ImSwitch switches, OS-SIM)
  DMD_DISABLE_PIXEL_EXPAND=0 1: stop the pixel-shift actuator (sharper gratings)
  DMD_MOCK=0                 1: no hardware, RAM framebuffer (development)
"""
import argparse
import logging
import os
import signal
import sys

from . import __version__
from .device import DMD
from .server import LogBuffer, make_server


def env_int(name, default):
    return int(os.environ.get(name, default))


def main(argv=None):
    p = argparse.ArgumentParser(prog="photondmd", description=__doc__.splitlines()[0])
    p.add_argument("--port", type=int, default=env_int("DMD_PORT", 8000))
    p.add_argument("--host", default=None, help="bind address (default: all, IPv4 and IPv6)")
    p.add_argument("--mock", action="store_true", default=bool(env_int("DMD_MOCK", 0)),
                   help="no hardware: RAM framebuffer, simulated controller")
    a = p.parse_args(argv)

    fmt = "%(asctime)s %(levelname)s %(name)s: %(message)s"
    logging.basicConfig(level=logging.INFO, format=fmt)
    buf = LogBuffer()
    buf.setFormatter(logging.Formatter(fmt))
    logging.getLogger().addHandler(buf)
    log = logging.getLogger("photondmd")
    log.info("photondmd %s starting%s", __version__, " (mock)" if a.mock else "")

    dmd = DMD(mock=a.mock, pwm=env_int("DMD_PWM", 50), pwm_max=env_int("DMD_PWM_MAX", 1023),
              light_on_start=bool(env_int("DMD_LIGHT_ON_START", 0)),
              disable_pixel_expand=bool(env_int("DMD_DISABLE_PIXEL_EXPAND", 0)))
    server = make_server(dmd, a.port, a.host)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))  # systemd stop -> light off below
    w, h = dmd.size
    log.info("serving http://%s:%d/  (%dx%d, %.2f Hz%s)", a.host or "*", a.port, w, h,
             dmd.fps, "" if dmd.fps_measured else " assumed")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        dmd.close()
        log.info("stopped; light off, controller in standby")


if __name__ == "__main__":
    main()
