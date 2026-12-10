# AtomS3 Lite laser firmware

MicroPython program that lets the Reachy Cat app switch the M5Stack Laser TX Unit over USB.
See `main.py` for the protocol and the safety rules (laser off at boot, 50% duty cap; the app starts at 20%, off after
0.5 s without a command).

## Hardware

1. Plug the Laser TX Unit's Grove cable into the AtomS3 Lite's Grove socket (the 4-pin socket on
   the side opposite the USB-C port).
2. Plug the AtomS3 Lite into the Reachy Mini's USB port (or your computer's, to flash it).

## Flash (once, from your computer)

```bash
pip install esptool mpremote

# 1. MicroPython for the ESP32-S3: download the "ESP32_GENERIC_S3" firmware .bin from
#    https://micropython.org/download/ESP32_GENERIC_S3/
#    Put the AtomS3 Lite in download mode: with USB plugged in, press and hold the reset button
#    on its side for ~2 s until the green LED lights (if not, see M5Stack's AtomS3 Lite docs).
esptool.py --chip esp32s3 erase_flash
esptool.py --chip esp32s3 write_flash -z 0 ESP32_GENERIC_S3-<version>.bin

# 2. Unplug and replug (normal mode), then copy the program:
mpremote cp main.py :main.py
mpremote reset
```

Where to put the laser on the head, and how the app helps you aim it: `../../mounting.md`.

## Test (laser points away from people and pets)

`main.py` runs at every power-up. With the board plugged in and the laser pointed at a wall:

```bash
python -c "import serial,time; s=serial.Serial('/dev/cu.usbmodem1101',115200); s.write(b'L 200\n'); time.sleep(0.3); s.write(b'L 200\n'); time.sleep(0.3)"
```

The laser lights for ~0.6 s and then switches off by itself (watchdog). Use your board's serial
port name (`ls /dev/cu.usbmodem*` on a Mac, `/dev/ttyACM0` on the robot).

On the robot the app finds the board by itself (Espressif USB vendor id 0x303A); the setting
"Laser port" can name the port explicitly if needed.
