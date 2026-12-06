import RPi.GPIO as GPIO
import time
import smbus # I2C
from PIL import Image
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # the repo's photondmd package
from photondmd.dlpc1438 import DLPC1438, Mode  # noqa: E402
import numpy as np

GPIO.setmode(GPIO.BCM)

HOST_IRQ = 6 # GPIO pin for HOST_IRQ
PROJ_ON = 5 # GPIO pin for PROJ_ON

i2c = smbus.SMBus(8) #confirgure i2c

# Configure it (NOTE: Mode.STANDBY can clear these settings, so call it again after standby)
DMD = DLPC1438(i2c, PROJ_ON, HOST_IRQ)
DMD.configure_external_print(LED_PWM=50) # not important, set it as default

DMD.switch_mode(Mode.EXTERNALPRINT)
DMD.expose_pattern(-1) 

# write data to framebuffer
h, w, c = 720, 1280, 4 # buffer size
fb = np.memmap('/dev/fb0', dtype='uint8', mode='w+', shape=(h,w,c))

# zero the framebuffer 
fb[:,:, 0] = 0 
fb[:,:, 1] = 0 
fb[:,:, 2] = 0 
#only red channel matters, which is fb[:,:, 2]
# convert to numpy array
log_frame = Image.open('openMLA_logo_1280x720.png')
log_pixeldata = np.array(log_frame)
grating_array0 = Image.open('SLM_0.25_1.50_33_wl488_ang0_pha0.png')
grating_array0 = np.array(grating_array0)
grating_array1 = Image.open('SLM_0.25_1.50_33_wl488_ang1_pha0.png')
grating_array1 = np.array(grating_array1)
grating_array2 = Image.open('SLM_0.25_1.50_33_wl488_ang2_pha0.png')
grating_array2 = np.array(grating_array2)



# while loop
for i in range(10):
    fb[:,:,2] = log_pixeldata
    time.sleep(10)
    fb[:,:,2] = grating_array0
    time.sleep(5)
    fb[:,:,2] = grating_array1
    time.sleep(5)
    fb[:,:,2] = grating_array2
    time.sleep(5)

DMD.stop_exposure()  

time.sleep(0.3)
DMD.switch_mode(Mode.STANDBY)  # leave system in standby

