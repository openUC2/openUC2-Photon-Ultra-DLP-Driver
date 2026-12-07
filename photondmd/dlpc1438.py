"""TI DLPC1438 driver over I2C, as wired on the openMLA Photon Ultra bridge board.

The register sequence is openMLA's (github.com/openMLA/photon-ultra-controller),
verified on hardware. Changes: bounded waits instead of endless loops, the I2C
answer as the ready signal (HOST_IRQ is not driven on this board), logging
instead of prints, no work at import time.

Pixel data does not go through this chip's I2C port: the Pi's DPI output feeds
the DLPC1438's parallel video port, so a pattern is whatever is in /dev/fb0.
I2C only switches modes and gates the LED ("exposure").
"""
import enum
import logging
import time

log = logging.getLogger("photondmd.dlpc1438")


class Mode(enum.IntEnum):
    STANDBY = 0xFF
    EXTERNALPRINT = 0x06  # light control, external pattern streaming: video in, LED gated by I2C
    TESTPATTERN = 0x01


class DLPC1438:
    """``i2c_bus`` is an smbus.SMBus, the pins are BCM numbers. Construction
    power-cycles the controller (PROJ_ON low, then high) and waits for it."""

    addr = 0x1B

    def __init__(self, i2c_bus, PROJ_ON_PIN, HOST_IRQ_pin, timeout_s=5.0):
        import RPi.GPIO as GPIO
        self._gpio = GPIO
        self.PROJ_ON, self.HOST_IRQ, self.i2c = PROJ_ON_PIN, HOST_IRQ_pin, i2c_bus
        if GPIO.getmode() is None:
            GPIO.setmode(GPIO.BCM)
        GPIO.setup(self.PROJ_ON, GPIO.OUT)
        # An input only so the DPI cannot drive it: nothing drives HOST_IRQ on this board.
        # Through a PROJ_ON cycle it reads whatever the Pi's pull resistor sets (openMLA's
        # wait for it to go high passed only while the floating line still read high).
        # Ready is the controller's I2C answer, about 0.5 s after PROJ_ON.
        GPIO.setup(self.HOST_IRQ, GPIO.IN)

        GPIO.output(self.PROJ_ON, GPIO.LOW)
        time.sleep(1)
        GPIO.output(self.PROJ_ON, GPIO.HIGH)
        t0 = time.time()
        while True:
            time.sleep(0.05)
            try:
                self.i2c.read_byte(self.addr)
                break
            except OSError:
                if time.time() - t0 > timeout_s:
                    raise TimeoutError(f"no I2C answer from 0x{self.addr:02X} {timeout_s:.0f} s after "
                                       "PROJ_ON: 12 V on the DLP board? ribbon cable? "
                                       "(sudo i2cdetect -y 8 must show 1b)")
        time.sleep(0.3)  # openMLA: needed after the first answer
        log.info("DLPC1438 online %.2f s after PROJ_ON", time.time() - t0)

    def _read(self, reg, n):
        return self.i2c.read_i2c_block_data(self.addr, reg, n)

    def _write(self, reg, data):
        return self.i2c.write_i2c_block_data(self.addr, reg, list(data))

    def read_mode(self) -> int:
        return self._read(0x06, 1)[0]

    def disable_pixel_expand(self):
        """Stop the pixel-shift actuator (sharper SIM gratings). 0xAA actuator
        output off, 0xA6 two segments, 0xC8 sub-frame order, 0x72 actuator gain 0."""
        self._write(0xAA, [0x00])
        self._write(0xA6, [0x02])
        self._write(0xC8, [0x01] * 5)
        self._write(0x72, [0x00])

    def switch_mode(self, new_mode: Mode):
        new_mode = Mode(new_mode)
        log.info("switching DLPC1438 to %s", new_mode.name)
        self._write(0x05, [new_mode])
        time.sleep(0.4)
        got = self.read_mode()
        if got != new_mode.value:
            raise RuntimeError(f"mode switch to {new_mode.name} failed (reads 0x{got:02X})")
        if new_mode == Mode.EXTERNALPRINT:
            time.sleep(1)

    def configure_external_print(self, LED_PWM: int):
        """LED current as a 10-bit PWM value (0..1023). STANDBY clears it."""
        if not (isinstance(LED_PWM, int) and 0 <= LED_PWM < 1024):
            raise ValueError("LED_PWM must be an int 0..1023")
        self._write(0xA8, [0x00, 0x04])
        self._write(0x54, [0x00, 0x00, 0x00, 0x00] + list(LED_PWM.to_bytes(2, "little")))
        self._write(0x14, [0x00])

    def expose_pattern(self, exposed_frames: int, dark_frames: int = 5):
        """LED on for ``exposed_frames`` video frames after ``dark_frames`` dark
        ones; -1 = until stop_exposure(). Timed by the controller, frame-exact."""
        if not 0 <= dark_frames < 65536:
            raise ValueError("dark_frames must be 0..65535")
        if exposed_frames == -1:
            exposed = [0xFF, 0xFF]
        elif 0 < exposed_frames < 65535:
            exposed = list(int(exposed_frames).to_bytes(2, "little"))
        else:
            raise ValueError("exposed_frames must be -1 or 1..65534")
        self._write(0xC1, [0x00] + list(int(dark_frames).to_bytes(2, "little")) + exposed)
        time.sleep(0.02)

    def stop_exposure(self):
        self._write(0xC1, [0x01, 0x00, 0x00, 0x00, 0x00])
        time.sleep(0.1)
