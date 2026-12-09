# reachy_cat: laser wiring

Parts:
- USB relay board (Otronic HID type or AliExpress LCUS-1). Both have 3 screw terminals:
  **NO** (normally open), **COM** (common), **NC** (normally closed).
- The cat laser pointer (button cells, push button).
- 2 thin, flexible wires, about 50–60 cm each (silicone wire, 26–28 AWG, or 2 DuPont jumpers
  joined together).
- Copper tape with conductive adhesive (about 2 EUR), a small piece of thin plastic (e.g. cut
  from a plastic folder), electrical tape or a zip tie.
- Only for the Otronic relay: a USB-C (male) to USB-A (female) adapter.

## Overview

```
                    ROBOT HEAD (moves)                       ROBOT BASE (fixed)
   ┌──────────────────────────────────────────┐
   │   camera ◉                               │
   │   laser ═══►  (flat on the side of the   │
   │   head, same way; see mounting.md)       │
   └──────────┬───────────────────────────────┘
              │ 2 thin wires
              │ (loose loop: slack for head tilt and body turn)
              │
              │                         ┌──────────────────────────┐   USB    ┌───────────────┐
              └────────────────────────►│ COM   USB RELAY BOARD    │◄════════►│ robot USB-C   │
                                        │ NO                       │ (adapter │ output        │
                                        │ NC  ← leave empty        │ for USB-A│               │
                                        └──────────────────────────┘  plug)   └───────────────┘
```

The relay acts as a remote-controlled finger that "presses the button" of the laser.
Use **COM + NO only**. NO means "open while the relay is unpowered", so the laser is OFF when
the app isn't running, the USB is unplugged or the robot is off. **Never use NC**: that would
switch the laser on whenever the relay is idle.

The relay sits in the base, next to the USB port. Only two thin wires go up to the head. That
is lighter and bends more easily than running a USB cable to the head, so the head moves
freely.

## The laser end: method A, no soldering (recommended)

Break the battery circuit with a thin "interrupter" and let the relay close it.

```
  Laser pointer, cap side (cutaway)

   ┌───────────────────────────────────────────────┐
   │ LENS ◄ [diode] [button TAPED DOWN] (+)(LR44)(LR44)(LR44)(−) │▓│ spring │ CAP │
   └───────────────────────────────────────────────┘
                                                             ▲
                                              interrupter goes here:
                                              between the last cell and the cap spring

  Interrupter (side view, about 6 × 25 mm):

        wire 1 ──┐  copper tape  (touches the battery)
                 ▼
            ════════════════
            ░░░ plastic ░░░  ← insulator: the two copper sides must NOT touch, not even at the edges
            ════════════════
                 ▲
        wire 2 ──┘  copper tape  (touches the spring)

  wire 1 ──► relay COM
  wire 2 ──► relay NO
```

Steps:
1. Unscrew the cap and check the cells. Most cheap pointers take 3× LR44 (4.5 V).
2. Make the interrupter: cut a thin plastic strip. Put copper tape on one side and press the
   bare end of wire 1 under it. Do the same on the other side with wire 2. Trim the copper
   tape slightly smaller than the plastic so the two sides can never touch.
3. Slide it between the last cell and the cap spring, with the copper-plastic-copper tab
   sticking out. Screw the cap back on gently; the wires come out through the thread gap.
4. Hold the button down permanently: wrap electrical tape tightly over it, or use a zip tie
   with a small piece of plastic as a pad. The laser now lights only when the relay closes.
5. Screw the wire ends into the relay: one into **COM**, the other into **NO** (either way
   round; polarity doesn't matter for a relay contact).

Quick test before mounting: briefly touch the two loose wire ends together. The laser should
light. Pull them apart and it goes off. If it lights with the wires apart, the two copper sides
are touching each other: fix the interrupter.

## The laser end: method B, two solder points (neater, more durable)

Solder one wire to each leg of the laser's push button and connect them to COM and NO. The
relay then "presses" the button directly. Batteries stay as they are, and there's nothing to
tape down.

```
   (+)cells ──── [push button] ──── laser diode ──── (−)
                   │        │
                 wire 1   wire 2
                   │        │
                  COM      NO      (relay)
```

## Do NOT

- Don't remove the button cells and run the laser straight from the robot's 5 V USB. Many
  cheap pointers have no current-limiting resistor and rely on the small cells' internal
  resistance, so 5 V can make the laser much stronger than its rated class, or burn it out.
- Don't connect anything to **NC**.
- Don't pull the wires tight: before fixing them, move the head by hand (robot off or motors
  off) to its extremes and turn the body, and check the loop still has slack.

## Best fit so far: M5Stack plug-together kit (no soldering, no batteries, no hub, no pointer)

Two fully assembled parts that connect with a plug-in Grove cable. The robot's USB powers
everything, and the laser module replaces the cat pointer.

```
 robot USB-C ══ USB-C cable ══► [M5Stack AtomS3 Lite]  (24×24×10 mm, 5 g, ESP32-S3)
                                     │ Grove port (5V, GND, 2 signal pins)
                                     │ Grove cable (plug-in, 4 thin wires, slack loop)
                                     ▼
                                [M5Stack Laser TX Unit] flat on the side of the head (mounting.md)
                                 (32×24×8 mm, 4.9 g, 650 nm, adjustable focus, LEGO holes)
```

Which robot USB port (checked on the robot, 2026-12-09): the **USB-C socket at the back of the
base**. It carries data: a cable inside runs from it up to the head board, onto the robot's
internal USB hub (the base's separate power socket is for charging). Plugged in there, the AtomS3
shows up as `/dev/ttyACM0` (Espressif 303a:1001) and the app finds it by itself. **Not** the
USB-C marked USB2 on the head board: that one is for connecting a computer *to* the robot
(reflashing with the SW1 switch on DOWNLOAD; keep SW1 on DEBUG), and a device plugged into it is
never seen.

Where the Grove cable goes on the AtomS3 Lite: M5Stack calls its Grove socket **"HY2.0-4P"**
(the same plug). It's the small white 4-pin socket **directly below the USB-C port, on the
same side**, and the USB-C cable and the Grove cable plug in at the same time. Its wires
(per M5Stack's docs): black = GND, red = 5V, yellow = G2, white = G1. The Laser TX is switched by
one of the two signal pins (G1 or G2); the firmware will check which.
The female pin headers on the back (G5–G8, G38, G39, 5V, GND) aren't needed.

Checked in the user's Chrome at TinyTronics (Eindhoven) on 2026-12-05:
- M5Stack AtomS3 Lite (C124): EUR 10.75, 100+ in stock.
  https://www.tinytronics.nl/en/development-boards/microcontroller-boards/with-wi-fi/m5stack-atom-s3-lite-esp32-s3-development-board
- M5Stack Laser TX Unit (U066): EUR 5.00, 8 in stock, Grove cable included.
  https://www.tinytronics.nl/en/platforms-and-systems/m5stack/unit/m5stack-laser-tx-unit
- Shipping: mailbox post EUR 2.95 (EUR 4.95 with track & trace). Orders placed Mon–Fri before
  17:00 ship the same day. The site warns of possible holiday delays.
- Total about EUR 18.70. You may also want a **longer Grove cable** (50 cm) if the included one
  doesn't reach from the USB port to the head with slack (price not checked), and a USB-C to
  USB-C cable if you don't have a short one.

Laser power: the Laser TX is listed at **5 mW (Class 3R)**, stronger than the Class 2 (≤1 mW)
the plan wants. Many 3 EUR cat pointers are the same, in practice. Mitigation: the firmware
drives the laser with fast PWM and a **hard cap on the duty cycle (e.g. ≤20%)**, so the average
output is about 1 mW, and it boots with the laser off. Plus the hardware-side watchdog (laser
off if the app goes silent for 0.5 s). Check the brightness against the old pointer before
playing with the cat.

## Variant: laser powered by the robot (no batteries)

Possible, but it takes different parts, so it isn't simpler:

```
 robot USB-C ──► small USB-C hub (2 ports)
                   ├── port 1 ══► USB relay board (control)
                   └── port 2 ══► USB power pigtail (USB-A plug → red +5 V / black GND)
                                     red +5V ──► relay COM
                                                 relay NO ──► laser module (+)
                                     black GND ─────────────► laser module (−)
```

- Replace the pointer with a laser module **rated for 5 V and 1 mW (Class 2)**, with a built-in
  resistor. Example: Olimex LASER-650nm (650 nm, max 1 mW, 3–5 V). Most cheap 5 V "KY-008"
  modules are 5 mW, which is too strong for a cat toy.
- The relay board's screw terminals have no 5 V output. The 5 V comes from a second USB port
  (hence the hub) through a USB power pigtail cable.
- It still needs 2 wires up to the head, the same as the battery version.
- Battery version for comparison: 3× LR44 hold about 110–150 mAh and the pointer draws about
  20–30 mA, so roughly 4–6 hours of laser-on time. At 10 minutes of play a day that lasts
  about a month, and a new set costs about 1 EUR.

## Variant: one USB board does both (robot power, no hub, no batteries, no soldering)

Instead of the relay, use a tiny USB microcontroller board. It plugs into the robot's single
USB-C port, takes 5 V from it, and switches the laser through a small MOSFET module. Everything
plugs together with DuPont jumper wires.

```
 robot USB-C ══(short USB-C↔USB-C cable)══► RP2040-Zero (with pin headers)
                                              │5V ─────────────► MOSFET module VIN+
                                              │GND ──────┬──────► MOSFET module VIN−
                                              │          └──────► MOSFET module GND (signal)
                                              │GP15 ────────────► MOSFET module TRIG/PWM
                                                                  MOSFET OUT+ ──► laser (+) ┐ 2 thin wires
                                                                  MOSFET OUT− ──► laser (−) ┘ up to the head
```

Parts (about 10–15 EUR):
- **RP2040-Zero** (Waveshare or a clone) **with pin headers already soldered**.
- **Logic-level MOSFET module** that switches at 3.3 V, e.g. a "D4184" or "AOD4184" module.
  *Not* the IRF520 module: it doesn't switch properly at 3.3 V.
- **5 V laser module, ≤1 mW (Class 2)** with a built-in resistor, e.g. Olimex LASER-650nm
  (650 nm, max 1 mW, 3–5 V).
- DuPont jumper wires (female–female), a short USB-C to USB-C cable, and 2 thin wires for the
  head.

Why it's the nicest option:
- Only one USB port, and no hub, batteries or soldering.
- **Hardware safety:** the board's firmware switches the laser off by itself if the app stops
  sending "keep on" for 0.5 s, even if the app hangs or crashes. A relay can't do that.
- Possible later: dimming (PWM) and blinking patterns.

Setup is once: install MicroPython on the board (hold BOOT, plug it into the Mac, drag one file
onto it). Claude then copies the small firmware script onto it. The app talks to it over the
same kind of serial link as the LCUS relay, using the CH340-free native USB driver that's
already present on the robot (`cdc_acm`).

## Mounting the laser

- Tape or clip it **right next to the camera, pointing parallel to the camera**, so the dot
  lands near the middle of the camera image. The app calibrates the exact offset, so it
  doesn't need to be perfect.
- Keep it light and make sure it doesn't touch the antennas or the body at any head position.

## Software test (once the relay arrives)

1. Plug the relay into the robot's USB-C port (via the adapter for the Otronic one).
2. Over SSH: `lsusb` should show a new device. A serial LCUS-1 also creates `/dev/ttyUSB0`; the
   HID Otronic board shows up as `/dev/hidraw*`.
3. The app switches it with a few lines of code; a relay "click" and its small LED mean it
   works. The laser module in the app also switches it off on exit and on any error.
