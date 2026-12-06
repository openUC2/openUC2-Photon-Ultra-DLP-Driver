"""The server in mock mode over real HTTP, and the framebuffer packing. No hardware."""
import json
import threading
import time
import urllib.error
import urllib.request
import zlib

import numpy as np
import pytest

from photondmd.device import DMD, Framebuffer, make_pattern
from photondmd.server import make_server, png_grey


@pytest.fixture(scope="module")
def base():
    dmd = DMD(mock=True, pwm=50, pwm_max=800)
    server = make_server(dmd, 0, "127.0.0.1")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{server.server_address[1]}", dmd
    server.shutdown()


def call(url, data=None, method=None, headers=None):
    if isinstance(data, dict):
        data, headers = json.dumps(data).encode(), {"Content-Type": "application/json"}
    req = urllib.request.Request(url, data=data, method=method, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as r:
        body = r.read()
        return json.loads(body) if r.headers["Content-Type"] == "application/json" else body


def test_status_and_ui(base):
    url, _ = base
    st = call(url + "/api/status")
    assert (st["width"], st["height"]) == (1280, 720) and st["mock"] and st["dlpc"]["ok"]
    assert st["light"] == {"on": False, "continuous": False, "pwm": 50, "pwm_max": 800,
                           "exposure_left_ms": 0.0}
    assert b"Photon Ultra DMD" in call(url + "/")


def test_raw_frames_plain_and_zlib(base):
    url, dmd = base
    frame = np.random.default_rng(1).integers(0, 255, (720, 1280), dtype=np.uint8)
    r = call(url + "/api/frame?source=test", frame.tobytes(), "PUT")
    assert r["seq"] == dmd.seq and np.array_equal(dmd.current, frame) and dmd.source == "test"
    flipped = frame[::-1].copy()
    call(url + "/api/frame", zlib.compress(flipped.tobytes(), 1), "PUT",
         {"Content-Encoding": "deflate"})
    assert np.array_equal(dmd.current, flipped)
    with pytest.raises(urllib.error.HTTPError) as e:
        call(url + "/api/frame", b"\x00" * 10, "PUT")
    assert e.value.code == 400


def test_png_roundtrip_and_preview(base):
    url, dmd = base
    pytest.importorskip("PIL")
    img = np.zeros((100, 200), np.uint8)
    img[40:60, 90:110] = 255
    call(url + "/api/frame", png_grey(img), "PUT", {"Content-Type": "image/png"})
    # centred 1:1: offset (1280-200)/2 = 540, (720-100)/2 = 310
    assert dmd.current[350:370, 630:650].min() == 255 and dmd.current.sum() == 400 * 255
    from io import BytesIO
    from PIL import Image
    preview = np.asarray(Image.open(BytesIO(call(url + "/api/frame.png?max=640"))))
    assert preview.shape == (360, 640) and preview.max() == 255


def test_patterns_match_imswitch_conventions(base):
    url, dmd = base
    call(url + "/api/pattern", {"kind": "disk", "cx": 100, "cy": 50, "radius": 5})
    ys, xs = np.nonzero(dmd.current)
    assert (round(xs.mean()), round(ys.mean())) == (100, 50)
    g = make_pattern("grating", 64, 1, period=8, duty=0.5)[0]
    assert g[:4].min() == 255 and g[4:8].max() == 0  # one period = 4 on, 4 off
    with pytest.raises(urllib.error.HTTPError) as e:
        call(url + "/api/pattern", {"kind": "nope"})
    assert e.value.code == 400


def test_light_and_timed_exposure(base):
    url, dmd = base
    assert call(url + "/api/light", {"on": True, "pwm": 5000})["pwm"] == 800  # clamped
    assert dmd.light_on and dmd.continuous
    r = call(url + "/api/expose", {"ms": 100, "dark_frames": 2})
    assert r["frames"] == round(100 * dmd.fps / 1000) and not r["continuous"] and r["on"]
    assert abs(r["ends_in_ms"] - (2 + r["frames"]) * 1000 / dmd.fps) < 1
    time.sleep(r["ends_in_ms"] / 1000 + 0.05)
    assert not call(url + "/api/status")["light"]["on"]
    call(url + "/api/light", {"on": True})
    assert not call(url + "/api/light", {"on": False})["on"]


def test_framebuffer_writes_grey_into_red_only():
    fb = Framebuffer.__new__(Framebuffer)
    grey = np.array([[0, 128, 255]], np.uint8)
    fb.bpp, fb.pixels = 32, np.zeros((1, 3), np.uint32)
    fb.write(grey)
    assert fb.pixels.view(np.uint8).reshape(1, 3, 4)[0, :, 2].tolist() == [0, 128, 255]
    assert fb.pixels.view(np.uint8).reshape(1, 3, 4)[0, :, [0, 1, 3]].max() == 0
    fb.bpp, fb.pixels = 16, np.zeros((1, 3), np.uint16)
    fb.write(grey)
    assert (fb.pixels >> 11).tolist() == [[0, 16, 31]] and (fb.pixels & 0x7FF).max() == 0
