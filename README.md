# openUC2 Photon Ultra DMD

The UV projector of the Anycubic Photon Ultra (TI DLPC1438, 1280 × 720 DMD, UV
LED) on a Raspberry Pi Zero 2 W, driven from [ImSwitch](https://github.com/openUC2/ImSwitch)
over one USB cable: patterns, the camera ↔ DMD calibration, drawing on the camera
image, and frame-exact UV pulses for photostimulation. The bridge board and the
DLPC1438 driver come from [openMLA/photon-ultra-controller](https://github.com/openMLA/photon-ultra-controller).

> **UV light.** Never look into the projector or its beam. The LED is off after
> boot and lights only while it is switched on from ImSwitch or the debug page.

## Quick start

1. Flash `openuc2-photondmd-sdcard-*.img.xz` from the
   [releases](../../releases) with Raspberry Pi Imager (no OS customisation) or `dd`.
2. Power the board (12 V for the projector) and plug the Pi's **USB** data port
   (not PWR IN) into the ImSwitch computer. The Pi appears as a network adapter
   and gives the computer an address (192.168.9.10-20; no internet route, no DNS).
3. Open **http://192.168.9.2:8000/** (or http://photondmd.local:8000/): the debug
   page shows the frame on the DMD and lets you send patterns and images, switch
   the light, run a timed exposure and read the log.
4. ImSwitch setup (with `"SLM"` in `availableWidgets`):

   ```json
   "slm": {"display": "network", "host": "192.168.9.2", "port": 8000, "settleTimeMs": 50}
   ```

   The "SLM / DMD" app then has the DMD light card (on/off, LED PWM, pulse),
   Calibrate (camera ↔ DMD), Draw on camera and Sequence. See
   [ImSwitch docs/SLM.md](https://github.com/openUC2/ImSwitch/blob/master/docs/SLM.md).

Windows: write `mode=rndis` (Windows 10) or `mode=ncm` (Windows 11) into
`usb-gadget.txt` on the boot partition (see `usb-gadget.txt.example`). Login:
`ssh pi@192.168.9.2`, password `youseetoo`; change it on a shared network.

## How it works

```
ImSwitch ──USB network──▶ Pi Zero 2 W ──DPI (GPIO 20-27, red byte)──▶ DLPC1438 ──▶ DMD
 SLMManager  HTTP :8000     photondmd  ──I2C bus 8 (GPIO 17/18)───────▶ (mode, LED, exposure)
```

* **Pattern**: the Pi's DPI output runs 1280 × 720 at 60 Hz (74.25 MHz). The
  pattern is the red byte of the 32 bpp framebuffer `/dev/fb0`; green and blue are
  not wired. GPIO 4-19 are given back as inputs at start (openMLA's
  `raspi-gpio set 4-19 ip`), GPIO 5 is PROJ_ON. HOST_IRQ (GPIO 6) is not driven
  on this board; the controller is ready once it answers on I2C.
* **Light**: in external-print mode the DMD shows the video only while the
  DLPC1438 *exposes*. Continuous light = an endless exposure; a timed exposure is
  counted in video frames by the DLPC1438 after a few dark frames (500 ms = 30
  frames at 60 Hz), so its length does not depend on the network.
* **photondmd** (Python stdlib + numpy, `photondmd/`) owns the framebuffer and the
  controller and serves the HTTP API and the debug page. A frame call returns
  after the frame is in the framebuffer and the next vertical blank has passed.
  Without hardware (`--mock`) it runs on a RAM framebuffer and a simulated
  controller, and its status says so.

## HTTP API

| Call | Body / query | Does |
|---|---|---|
| `GET /api/status` | | size, fps, controller, light, current frame, errors |
| `PUT /api/frame` | raw 8-bit grey, 1280 × 720 bytes, row-major; `Content-Encoding: deflate` for zlib; or an image file (`Content-Type: image/*`, centred 1:1); `?source=label` | show it |
| `GET /api/frame.png` | `?max=640` | the frame on the DMD (preview) |
| `POST /api/pattern` | `{"kind": "grating", "period": 12, "angle": 0, "duty": 0.5, "phase": 0}`; also `blank`, `checkerboard`, `disk` (`cx`, `cy`, `radius`), `grid` (`nx`, `ny`, `radius`) | show a built-in pattern (same as ImSwitch's) |
| `POST /api/light` | `{"on": true, "pwm": 200}`, either key | continuous light, LED PWM 0..1023 (capped by `DMD_PWM_MAX`) |
| `POST /api/expose` | `{"ms": 500, "dark_frames": 2}` | timed exposure, returns at once with `frames`, `ends_in_ms` |
| `POST /api/reinit` | | power-cycle the DLPC1438 (light off) |
| `GET /api/log` | | recent log lines |

```python
import urllib.request, zlib
import numpy as np

frame = np.zeros((720, 1280), np.uint8)
frame[300:420, 580:700] = 255
req = urllib.request.Request("http://192.168.9.2:8000/api/frame",
                             zlib.compress(frame.tobytes(), 1),
                             {"Content-Encoding": "deflate"}, method="PUT")
print(urllib.request.urlopen(req).read())   # {"seq": ..., "ms": ...}
```

## ImSwitch

`slm.display = "network"` (`SLMManager` / `slm_display.NetworkDisplay`) sends every
pattern, image, camera mask and sequence frame to the DMD. On top of the usual SLM
calls (docs/SLM.md):

* `setSLMLight(on, pwm)` and `exposeSLM(durationMs, darkFrames)`: the light card.
* Automatic calibration and synchronised sequence acquisition switch the light on
  for the run and back off afterwards. Closing or reopening the output switches
  it off.
* Photostimulation: calibrate once, draw the region on the camera image
  (Draw on camera → Project), then Expose with the pulse length.

## Settings

`photondmd.env` on the boot partition, read at every start (edit it with the card
in any computer): `DMD_PORT`, `DMD_PWM` (LED PWM after start), `DMD_PWM_MAX` (cap
for every request), `DMD_LIGHT_ON_START` (1 for a DMD lit by an external laser,
OS-SIM), `DMD_DISABLE_PIXEL_EXPAND`, `DMD_MOCK`.

## Watchdog

* **USB link** (`photondmd-usb-watchdog`): when the computer takes no data from the Pi for
  about 15 s, the UV light goes off and the Pi plugs its USB in again by itself. A pulled
  cable or a sleeping computer also switches the light off (not with
  `DMD_LIGHT_ON_START=1`). `journalctl -u photondmd-usb-watchdog` shows when.
* **Freeze**: the Pi's hardware watchdog restarts a Pi that hangs for 15 s.

## Update a Pi without internet

```bash
ssh pi@192.168.9.2 mkdir -p /tmp/photondmd-src
scp -r photondmd sd-image pi@192.168.9.2:/tmp/photondmd-src/
ssh -t pi@192.168.9.2 'sudo bash /tmp/photondmd-src/sd-image/install-photondmd.sh && sudo reboot'
```

The installer is the one the image build runs. It asks apt only for what is
missing, so it runs offline on a Pi that has numpy, RPi.GPIO and smbus. It
replaces the legacy `g_ether` gadget, moves the console off the DMD (to tty3) and sets the
hostname to `photondmd`. Stop an older DMD server first; the installer warns when
port 8000 is in use.

## Troubleshooting

| Symptom | Look at |
|---|---|
| No network adapter on the computer | the first boot takes 1-2 min (resize, SSH keys, one reboot); cable in the USB port (not PWR IN) and a data cable; Windows needs `mode=rndis`/`ncm` |
| Pi never boots, `cmdline.txt` still has `init=...firstboot` | the kernel console is missing: `cmdline.txt` must contain `console=tty3` (the first image, release `test`, lacks it; add it to the end of the line) |
| Adapter but no answer at 192.168.9.2 | no DHCP lease: try http://169.254.9.2:8000/ or photondmd.local (the computer gets .10-.20, the Pi is .2) |
| It worked, now no answer at 192.168.9.2 | the USB link is stuck (after a transmission error on the bus): the watchdog replugs it within half a minute; else pull the cable and plug it in again |
| Nothing on HDMI | HDMI is off so `/dev/fb0` is the DMD; to debug, delete `video=HDMI-A-1:d` from `cmdline.txt` and change `console=tty3` to `console=tty1` |
| `dlpc: no I2C answer from 0x1B` in the status | projector without 12 V, or the ribbon cable; `sudo i2cdetect -y 8` must show `1b`; then Re-initialise |
| Pattern sent, DMD dark | the light is off: switch it on, or run a timed exposure |
| `dlpc: ... /dev/i2c-8 missing` | `i2c-dev` not loaded (`/etc/modules-load.d/photondmd.conf`). The DLPC1438 is on bus **8**: `i2cdetect -y 8`, not 1. Do not enable I2C in raspi-config: it puts GPIO 2/3, the DPI sync lines, on bus 1 |
| `framebuffer ... 16 bpp` | `cmdline.txt` needs `video=DPI-1:1280x720-32`; the kernel ignores a bare `video=DPI-1:-32` |
| Logs | debug page → Log, or `journalctl -u photondmd -f` |

## Development

```bash
python3 -m photondmd --mock --port 8000     # any computer: RAM framebuffer, simulated controller
python3 -m pytest tests                      # needs numpy, pillow, pytest
```

Pushing a `v*` tag builds the SD image (`.github/workflows/build-sd-image.yml`):
Raspberry Pi OS Lite Bookworm arm64 in a qemu chroot, `sd-image/install-photondmd.sh`,
then checks that the services are enabled and the boot configuration is in place.

| Folder | Contents |
|---|---|
| `photondmd/` | the Pi software: DLPC1438 driver, framebuffer, HTTP server, debug page |
| `sd-image/` | installer, USB gadget, systemd units, default settings |
| `tests/` | server and framebuffer tests (mock hardware) |
| `examples/` | openMLA demo and pattern scripts, SIM pattern sets, the earlier FastAPI servers |
| `analysis/` | OS-SIM reconstruction scripts and notebooks |
| `hardware/` | bridge PCB (KiCad) and enclosure (FreeCAD) |
| `docs/` | manual DPI/I2C setup background, Windows ICS repair, reference configs |

## Hardware

The bridge board replaces the Photon Ultra's mainboard for the projector only: it
powers the Pi Zero 2 W and the eViewTek DLP board and carries the parallel video
and I2C lines. It does not drive the printer's LCD, motor or slicer. PCB, BOM and
costs: [hardware/pcb](hardware/pcb/README.md); enclosure: [hardware/enclosure](hardware/enclosure/README.md).
Background on the projector: [Photon Ultra teardown](https://nemoandrea.github.io/blog/Anycubic_DLP_teardown/).
For DLPC1438 projectors with an SPI interface see
[openMLA/elegoo-mars-4-dlp-controller](https://github.com/openMLA/elegoo-mars-4-dlp-controller).

![bridge PCB](docs/media/pcb_3D_front.PNG)

Developed in the [openMLA project](https://github.com/openMLA) (open hardware
lithography); OS-SIM patterns and reconstruction from
[haikew/DMDController](https://github.com/haikew/DMDController); ImSwitch integration
and SD image by openUC2. Hardware CERN-OHL-W-2.0, software MIT (see `LICENSE`).
