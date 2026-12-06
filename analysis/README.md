# OS-SIM analysis

Optical sectioning from three phase-shifted grating images (patterns in
`examples/patterns/`, e.g. `sine_p12_s4`), run on the computer, not the Pi.

| File | What it does |
|---|---|
| `ossim_simple.py` | classic IOS: `sqrt((I1-I2)² + (I1-I3)² + (I2-I3)²)` |
| `ossim_complex.py` | IOS with registration and background correction |
| `ossim_reconstruction_gui.py` | GUI and CLI: pick three frames, RMS or in-phase demodulation |
| `grating_generator.ipynb` | make phase-stepped grating patterns |
| `fouriertransform.ipynb`, `convert_images_to_grayscale.ipynb` | inspection helpers |

```bash
pip install numpy pillow opencv-python scikit-image tifffile   # tkinter for the GUI
```

With ImSwitch, upload the three patterns as an SLM sequence and run a synchronised
acquisition: one camera frame per pattern in one OME-TIFF.
