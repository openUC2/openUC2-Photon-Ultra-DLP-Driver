"""The projector: frames into the DPI framebuffer, the UV LED through the DLPC1438.

Board wiring (openMLA bridge PCB, fixed): DPI red channel = DMD pixel data
(GPIO 20-27), PROJ_ON = GPIO5, HOST_IRQ = GPIO6, software I2C bus 8 on GPIO17/18.

``DMD(mock=True)`` (or any missing piece of hardware) runs on a RAM framebuffer
and a simulated controller, so the server, the web UI and ImSwitch can be
tested on any computer. The status says what is real and what is not.
"""
import fcntl
import logging
import mmap
import os
import struct
import threading
import time

import numpy as np

log = logging.getLogger("photondmd")

PROJ_ON, HOST_IRQ, I2C_BUS = 5, 6, 8
FB_DEVICE = "/dev/fb0"
FBIOGET_VSCREENINFO, FBIOPUT_VSCREENINFO = 0x4600, 0x4601
FBIO_WAITFORVSYNC = 0x40044620  # _IOW('F', 0x20, __u32)
FB_ACTIVATE_FORCE = 128


# ───────────────────────────── patterns ─────────────────────────────
# Same kinds and parameters as ImSwitch's SLMManager, so a calibration spot
# shown from here and from ImSwitch lands on the same mirrors.

def make_pattern(kind, w, h, value=255, period=32.0, angle=0.0, duty=0.5, phase=0.0,
                 sinusoidal=False, cx=-1.0, cy=-1.0, radius=20.0, nx=3, ny=3):
    value = int(np.clip(int(value), 0, 255))
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    if kind == "blank":
        return np.full((h, w), value, np.uint8)
    if kind == "checkerboard":
        half = max(1, int(round(float(period) / 2)))
        return ((((x // half) + (y // half)) % 2) * value).astype(np.uint8)
    if kind == "grating":
        t = np.deg2rad(float(angle))
        proj = (x * np.cos(t) + y * np.sin(t)) / max(2.0, float(period)) + float(phase)
        img = 0.5 + 0.5 * np.cos(2 * np.pi * proj) if sinusoidal else (proj % 1.0) < float(duty)
        return np.round(img * value).astype(np.uint8)
    if kind == "disk":
        cx = w / 2 if float(cx) < 0 else float(cx)
        cy = h / 2 if float(cy) < 0 else float(cy)
        r = max(1.0, float(radius))
        return (((x - round(cx)) ** 2 + (y - round(cy)) ** 2 <= r * r) * value).astype(np.uint8)
    if kind == "grid":
        img = np.zeros((h, w), np.uint8)
        nx, ny, r = max(1, int(nx)), max(1, int(ny)), max(1.0, float(radius))
        for i in range(nx):
            for j in range(ny):
                px, py = round((i + 0.5) * w / nx), round((j + 0.5) * h / ny)
                img[(x - px) ** 2 + (y - py) ** 2 <= r * r] = value
        return img
    raise ValueError(f"unknown pattern {kind!r}: blank, checkerboard, grating, disk, grid")


PATTERNS = ("blank", "checkerboard", "grating", "disk", "grid")


# ───────────────────────────── framebuffer ─────────────────────────────

class Framebuffer:
    """/dev/fb0 as 16 or 32 bpp. The grey value goes into the red channel only:
    that is what the bridge board wires to the DLPC1438 (green/blue stay 0)."""

    def __init__(self, path=FB_DEVICE):
        self.path = path
        self.fd = os.open(path, os.O_RDWR)
        var = bytearray(160)
        fcntl.ioctl(self.fd, FBIOGET_VSCREENINFO, var)
        w, h, _xv, _yv, _xo, _yo, bpp = struct.unpack_from("7I", var)
        # With the console kept off the DMD nothing may have set the mode yet and
        # the DPI output would stay dark: activate it ourselves.
        try:
            struct.pack_into("I", var, 84, FB_ACTIVATE_FORCE)
            fcntl.ioctl(self.fd, FBIOPUT_VSCREENINFO, var)
        except OSError as e:
            log.warning("could not re-activate %s: %s", path, e)
        try:
            with open(f"/sys/class/graphics/{os.path.basename(path)}/stride") as f:
                stride = int(f.read())
        except (OSError, ValueError):
            stride = w * bpp // 8
        if bpp not in (16, 32):
            raise RuntimeError(f"{path} is {bpp} bpp; add video=DPI-1:1280x720-32 to cmdline.txt")
        if bpp == 16:
            log.warning("%s is 16 bpp: grey levels are cut to 5 bits; add "
                        "video=DPI-1:1280x720-32 to cmdline.txt", path)
        self.size, self.bpp = (w, h), bpp
        self.mm = mmap.mmap(self.fd, stride * h, mmap.MAP_SHARED, mmap.PROT_READ | mmap.PROT_WRITE)
        dtype = np.uint32 if bpp == 32 else np.uint16
        self.pixels = np.frombuffer(self.mm, dtype).reshape(h, stride * 8 // bpp)[:, :w]

    def write(self, grey):
        if self.bpp == 32:  # XRGB8888: red is bits 16..23
            self.pixels[:] = grey.astype(np.uint32) << 16
        else:  # RGB565: red is the top 5 bits
            self.pixels[:] = (grey.astype(np.uint16) >> 3) << 11

    def wait_vsync(self) -> bool:
        try:
            fcntl.ioctl(self.fd, FBIO_WAITFORVSYNC, struct.pack("I", 0))
            return True
        except OSError:
            return False

    def measure_fps(self, n=30):
        if not self.wait_vsync():
            return None
        t0 = time.perf_counter()
        for _ in range(n):
            self.wait_vsync()
        return n / (time.perf_counter() - t0)


class RamFramebuffer:
    bpp = 32

    def __init__(self, w=1280, h=720):
        self.size, self.path = (w, h), "ram"

    def write(self, grey):
        pass

    def wait_vsync(self):
        return False

    def measure_fps(self, n=30):
        return None


class MockDLPC:
    """Accepts every command; lets the server run without the projector."""

    def disable_pixel_expand(self): pass
    def configure_external_print(self, LED_PWM): pass
    def switch_mode(self, new_mode): pass
    def expose_pattern(self, exposed_frames, dark_frames=5): pass
    def stop_exposure(self): pass
    def read_mode(self): return 0x06


# ───────────────────────────── the device ─────────────────────────────

class DMD:
    """Owns the framebuffer and the controller; every call is serialised."""

    def __init__(self, mock=False, pwm=50, pwm_max=1023, light_on_start=False,
                 disable_pixel_expand=False, dark_frames=2):
        self.mock = mock
        self.pwm_max = int(np.clip(pwm_max, 0, 1023))
        self.pwm = int(np.clip(pwm, 0, self.pwm_max))
        self.dark_frames = int(dark_frames)
        self.disable_pixel_expand = disable_pixel_expand
        self._lock = threading.RLock()
        self.errors = {}
        self.continuous = False
        self.exposure_until = 0.0
        self.seq, self.source, self.shown_at = 0, "", 0.0
        self.t_start = time.time()
        self.fb = self._open_framebuffer()
        self.size = self.fb.size
        self.current = np.zeros(self.size[::-1], np.uint8)
        self.fb.write(self.current)
        if not mock:
            self._free_dpi_gpios()
        self.dlpc = None
        self.reinit()
        if light_on_start:
            self.light(on=True)
        measured = self.fb.measure_fps()
        self.fps = measured if measured and 20 < measured < 250 else 60.0
        self.fps_measured = bool(measured)

    def _open_framebuffer(self):
        if self.mock:
            return RamFramebuffer()
        try:
            return Framebuffer()
        except Exception as e:
            self.errors["framebuffer"] = f"{type(e).__name__}: {e}"
            log.error("framebuffer unavailable, frames go nowhere: %s", e)
            return RamFramebuffer()

    def _free_dpi_gpios(self):
        """The DPI overlay claims GPIO 0-27, but only the red byte (20-27) and the
        clock/sync lines (0-3) carry video. Give 4-19 back as inputs (openMLA's
        `raspi-gpio set 4-19 ip`), or green/blue garbage drives PROJ_ON, HOST_IRQ
        and the I2C lines. Must run after the framebuffer is open."""
        try:
            import RPi.GPIO as GPIO
            GPIO.setwarnings(False)
            GPIO.setmode(GPIO.BCM)
        except Exception as e:
            self.errors["gpio"] = f"{type(e).__name__}: {e}"
            log.error("could not free GPIO 4-19: %s", e)
            return
        busy = []
        for pin in range(4, 20):
            if pin == PROJ_ON:
                continue
            try:
                GPIO.setup(pin, GPIO.IN)
            except Exception:  # rpi-lgpio: the i2c-gpio driver owns 17/18 and sets them itself
                busy.append(pin)
        if busy:
            log.info("GPIO %s not freed (in use by a kernel driver)", busy)

    def reinit(self):
        """Power-cycle the DLPC1438 and bring it to external-print mode, light off."""
        with self._lock:
            self.errors.pop("dlpc", None)
            self.continuous, self.exposure_until = False, 0.0
            if self.mock:
                self.dlpc = MockDLPC()
                return
            try:
                import smbus
                from .dlpc1438 import DLPC1438, Mode
                if not os.path.exists(f"/dev/i2c-{I2C_BUS}"):
                    raise FileNotFoundError(
                        f"/dev/i2c-{I2C_BUS} missing: needs the i2c-gpio overlay (bus {I2C_BUS}, "
                        "GPIO 17/18) in config.txt and the i2c-dev module (modules-load.d)")
                dlpc = DLPC1438(smbus.SMBus(I2C_BUS), PROJ_ON, HOST_IRQ)
                if self.disable_pixel_expand:
                    dlpc.disable_pixel_expand()
                dlpc.configure_external_print(LED_PWM=self.pwm)
                dlpc.switch_mode(Mode.EXTERNALPRINT)
                self.dlpc = dlpc
            except Exception as e:
                self.dlpc = None
                self.errors["dlpc"] = f"{type(e).__name__}: {e}"
                log.error("DLPC1438 init failed: %s", e)

    def _need_dlpc(self):
        if self.dlpc is None:
            raise RuntimeError("DLPC1438 not initialised: " + self.errors.get("dlpc", "?"))
        return self.dlpc

    # ── frames ──
    def show(self, grey, source="frame"):
        w, h = self.size
        if grey.shape != (h, w):
            raise ValueError(f"frame is {grey.shape[1]}x{grey.shape[0]}, display is {w}x{h}")
        with self._lock:
            t0 = time.perf_counter()
            self.fb.write(grey)
            self.current = grey
            # The scanout running now may be torn; the next one is whole.
            self.fb.wait_vsync()
            self.seq += 1
            self.source, self.shown_at = source, time.time()
            return {"seq": self.seq, "ms": round((time.perf_counter() - t0) * 1000, 2)}

    # ── light ──
    @property
    def light_on(self):
        return self.continuous or time.time() < self.exposure_until

    def light(self, on=None, pwm=None):
        """LED PWM (0..pwm_max) and continuous exposure on/off. None = keep."""
        with self._lock:
            dlpc = self._need_dlpc()
            if pwm is not None:
                pwm = int(np.clip(int(pwm), 0, self.pwm_max))
                if pwm != self.pwm:
                    dlpc.configure_external_print(LED_PWM=pwm)
                    self.pwm = pwm
                    if self.continuous:  # apply the new current to the running exposure
                        dlpc.stop_exposure()
                        dlpc.expose_pattern(-1, self.dark_frames)
            if on is True and not self.continuous:
                if time.time() < self.exposure_until:
                    dlpc.stop_exposure()
                dlpc.expose_pattern(-1, self.dark_frames)
                self.continuous, self.exposure_until = True, 0.0
            elif on is False:
                dlpc.stop_exposure()
                self.continuous, self.exposure_until = False, 0.0
            return self.light_status()

    def expose(self, ms, dark_frames=None):
        """LED on for ``ms`` (rounded to whole video frames), timed by the DLPC1438
        after ``dark_frames`` dark frames. Returns at once."""
        dark = self.dark_frames if dark_frames is None else int(dark_frames)
        frames = max(1, round(float(ms) * self.fps / 1000.0))
        if frames > 65534:
            raise ValueError(f"{ms} ms is longer than 65534 frames; use light on/off")
        with self._lock:
            dlpc = self._need_dlpc()
            if self.light_on:
                dlpc.stop_exposure()
            dlpc.expose_pattern(frames, dark)
            now = time.time()
            self.continuous = False
            self.exposure_until = now + (dark + frames) / self.fps
            return {"frames": frames, "dark_frames": dark, "ms": frames * 1000.0 / self.fps,
                    "ends_in_ms": (self.exposure_until - now) * 1000.0, **self.light_status()}

    def light_status(self):
        return {"on": self.light_on, "continuous": self.continuous, "pwm": self.pwm,
                "pwm_max": self.pwm_max,
                "exposure_left_ms": max(0.0, (self.exposure_until - time.time()) * 1000.0)}

    def status(self):
        w, h = self.size
        mode = None
        if self.dlpc is not None:
            try:
                with self._lock:
                    mode = f"0x{self.dlpc.read_mode():02X}"
            except Exception as e:
                mode = f"read failed: {e}"
        return {"name": "photondmd", "width": w, "height": h, "bpp": self.fb.bpp,
                "framebuffer": self.fb.path, "fps": round(self.fps, 3),
                "fps_measured": self.fps_measured, "mock": self.mock,
                "dlpc": {"ok": self.dlpc is not None, "mode": mode},
                "errors": self.errors, "light": self.light_status(),
                "frame": {"seq": self.seq, "source": self.source, "shown_at": self.shown_at},
                "patterns": list(PATTERNS), "uptime_s": round(time.time() - self.t_start, 1)}

    def close(self):
        """Light off and the controller to standby; the DMD goes dark."""
        with self._lock:
            if self.dlpc is not None and not self.mock:
                try:
                    from .dlpc1438 import Mode
                    self.dlpc.stop_exposure()
                    self.dlpc.switch_mode(Mode.STANDBY)
                except Exception as e:
                    log.warning("shutdown: %s", e)
