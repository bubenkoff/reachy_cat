# Reachy Cat laser firmware for the M5Stack AtomS3 Lite (MicroPython, ESP32-S3).
#
# The Laser TX Unit sits on the AtomS3 Lite's Grove socket (HY2.0-4P: GND, 5V, G2, G1). The robot
# talks to the board over its USB serial port, newline-terminated ASCII:
#
#     L <permille>    laser at that PWM duty, 0..1000 (0 = off); capped at MAX_PERMILLE
#     ?               reply with the current state, e.g. "laser 200"
#
# Safety, independent of the robot:
# - the laser is off at power-up and after any reset;
# - the duty is capped at MAX_PERMILLE (the app caps it too);
# - the laser switches off if no command arrives for WATCHDOG_MS (the app re-sends every 150 ms
#   while the laser is on), so a crashed app or a pulled cable can't leave it on.

import select
import sys
import time

from machine import PWM, Pin

MAX_PERMILLE = 500  # 50%: ~2.5 mW average from the 5 mW module; the app defaults to 20%
WATCHDOG_MS = 500
PWM_FREQ_HZ = 1000
GROVE_PINS = (2, 1)  # Grove signal lines; the Laser TX Unit uses one, the other is unconnected

lasers = []
for n in GROVE_PINS:
    Pin(n, Pin.OUT, value=0)
    lasers.append(PWM(Pin(n), freq=PWM_FREQ_HZ, duty_u16=0))

state = {"permille": 0, "last_cmd": time.ticks_ms()}


def set_laser(permille):
    permille = max(0, min(MAX_PERMILLE, permille))
    for pwm in lasers:
        pwm.duty_u16(permille * 65535 // 1000)
    state["permille"] = permille


def handle(line):
    line = line.strip()
    if line.startswith("L"):
        try:
            set_laser(int(line[1:]))
        except ValueError:
            set_laser(0)
        state["last_cmd"] = time.ticks_ms()
    elif line == "?":
        sys.stdout.write("laser %d\n" % state["permille"])


set_laser(0)
poll = select.poll()
poll.register(sys.stdin, select.POLLIN)
buf = ""
while True:
    if poll.poll(50):
        ch = sys.stdin.read(1)
        if ch == "\n":
            handle(buf)
            buf = ""
        elif ch and len(buf) < 32:
            buf += ch
        else:
            buf = ""  # garbage: drop it
    if state["permille"] and time.ticks_diff(time.ticks_ms(), state["last_cmd"]) > WATCHDOG_MS:
        set_laser(0)
