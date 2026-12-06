# Examples

Scripts from the openMLA project and the first DMD experiments. They talk to the
hardware directly (framebuffer + DLPC1438), so stop the service first and run
them from this folder:

```bash
sudo systemctl stop photondmd
cd examples && python3 openmla_demo.py
sudo systemctl start photondmd
```

| Script | What it does |
|---|---|
| `openmla_demo.py` | openMLA's demo: logo and test patterns through the DLPC1438 |
| `dmd_show_images.py`, `dmd_test1.py`, `dmd_freeze.py` | show PNG patterns (32 bpp framebuffer) |
| `dmd_RGB565.py` | the same for a 16 bpp framebuffer |
| `ImageCreator.py`, `pattern.py` | make grating / blank BMPs |
| `patterns/` | binary and sine SIM gratings (period p, phase steps s) |
| `legacy/` | the FastAPI servers that came before `photondmd` (not maintained) |

With the service running, the same is easier over HTTP, e.g.
`curl -X PUT --data-binary @patterns/sine_p12_s4/sine_p12_s4_idx00.png -H "Content-Type: image/png" http://192.168.9.2:8000/api/frame`.
