# reachy_cat: plan

Status: **DRAFT, waiting for your answers** (fill in the `Answer:` lines at the bottom)

## 1. What I understand you want

A Reachy Mini Wireless app that plays with your cat:

1. A small laser pointer is fixed to the robot's head, so it points wherever the head points.
2. The robot watches the room with its camera, which is also in the head.
3. When it sees the cat, it switches the laser on and moves the dot around the floor near the cat
   so the cat chases it.
4. When the game is over, or the cat leaves, the laser switches off and the robot goes back to
   watching.

## 2. Proposed approach

### 2.1 App flavour: Python (not JS)

The guide's default is a JS (browser) app, but this one fits the Python flavour better:

- It should work **unattended**: the cat shows up whenever it likes, not while a browser tab
  happens to be open.
- It runs a **real-time vision loop**: detect the cat, find the laser dot, move the head about
  20–30 times a second.
- It has to switch **extra hardware** (the laser) on and off, which a browser can't do.
- It works on your **home network, with no internet** needed.

Where the Python code runs:

- **Phase 1, on your Mac.** The Mac connects to the robot over WiFi (the camera is streamed to the
  Mac). That gives full computing power for cat detection, which makes development easy.
- **Phase 2 (optional), on the robot.** Moving the app onto the robot's own small computer (a
  Raspberry Pi CM4) means the Mac doesn't need to be on. Its processor is weak, so detection
  would have to run slower or with a smaller model. We decide after phase 1 works.

The app is created with `reachy-mini-app-assistant` (never by hand) and gets a small web page
(`static/`) you can open on your phone: start/stop, live camera view with the detection drawn on
it, and calibration.

### 2.2 How it works

```
camera frame ──► cat detector ──► where is the cat? (box in the image)
            └──► laser-dot finder ──► where is the dot now? (bright red spot)
                                   │
          play behaviour ──► where should the dot go next? (a spot on the floor near the cat)
                                   │
          control loop (~50 Hz, the only code that moves the robot)
            └► turn the head so the dot moves toward that spot
```

- **Cat detection:** a small pretrained object detector (YOLO "nano" size, trained on COCO, which
  already has a "cat" class), run several times a second.
- **Aiming = a calibrated beam** (changed 2026-12-06 from visual servoing, which would have to
  find the dot in every picture while it moves): the laser is fixed to the head, so its beam is
  a fixed line in the head's frame. A one-button calibration measures that line: the robot looks
  at 9 floor spots, finds the dot at each by switching the laser off and on and comparing the
  pictures, and fits a line. Then the head can be aimed at any floor point directly. A mounting
  helper guides the physical placement in millimetres, and a live check during games notices if
  the laser was knocked and recalibrates. Placement: `mounting.md`.
- **Movement:** following the guide, there is one control loop and one place that sends motion
  targets (`set_target`) to the robot, plus safe motor on/off handling so the head never jerks.
- **Antennas:** they twitch like ears when the cat is spotted, and pressing an antenna
  starts/stops a game with no phone needed.

### 2.3 The play behaviour (what makes it fun, not just a dot following the cat)

- The dot behaves like **prey**: quick dashes, sudden stops, slow creeping, "hiding" (laser off
  for a moment), and running *away* from the cat rather than towards it.
- It stays on the floor **in front of / beside** the cat, never on the cat.
- Games are **short** (e.g. 3–5 minutes), with a cooldown before the next one, so the cat stays
  interested and doesn't get overexcited.
- A game ideally **ends on something the cat can actually catch**: the dot comes to rest on a
  real toy or treat spot (a fixed spot you choose during setup), then the laser switches off.
  Vets recommend this: chasing a light that can never be caught can frustrate some cats.

### 2.4 Safety (laser + cat eyes)

- Use only a **Class 1 or Class 2 laser (under 1 mW)**. Many cheap "cat toy" lasers are labelled
  that way, but stronger ones (Class 3R and above) can damage cat and human eyes.
- In software:
  - the dot is never aimed at the cat's box, and the upper part of the box (the head) gets an
    extra margin;
  - head pitch is limited so the beam always points **downwards** (never at eye level across
    the room);
  - the laser switches off immediately if the cat is lost, the app crashes, the head moves
    unexpectedly or a game reaches its time limit (a watchdog: the laser stays on only while the
    app keeps saying "still OK").
- The mount must be light and must not stop the head from moving freely.

### 2.5 Milestones

1. Environment setup: install the SDK, clone the reference apps, connect to the robot.
2. Create the app with `reachy-mini-app-assistant` (published to Hugging Face, see Q6).
3. Laser on/off from code (depends on Q2).
4. Camera + cat detection shown live in the web UI (no movement yet).
5. Laser-dot detection + calibration. (Done in the simulator, 2026-12-06.)
6. Aiming: the head moves the dot to a tapped point on the camera image (tested on the floor,
   without the cat). (Done in the simulator, 2026-12-06: "Test aim" on the phone page.)
7. Play behaviour + safety rules + game timing.
8. Test with the real cat, tune, then optionally move it onto the robot (phase 2).

## 3. Questions for you

**Q1. Laser hardware.** What laser do you have or plan to buy (link or model)? What is its power
or class, and how is it powered (button cell, USB, 3–5 V wires)?
Answer: for now a cheap ~3 EUR cat laser pointer (from the user, 2026-12-05).
Notes:
- These usually run on 3 button cells (about 4.5 V) and have a push button you must hold down.
  To switch it from software we either wire a transistor across the button, or remove the cells
  and power it through wires from a switchable supply (see Q2). Both are simple with an ESP32.
- Cheap pointers are often stronger than their label says. Check the printed class: Class 2,
  under 1 mW, is OK. "Class 3A/3R, <5 mW" or no label at all: treat it as too strong for cat
  play and consider a labelled 1 mW laser diode module (about 2 EUR) instead.
- For the first milestones (detection, aiming tests on the floor) we can tape the button down
  and only insert the batteries while testing.

**Q2. How should the software switch the laser on/off?** What I found on the robot over SSH
(2026-12-05): the CM4 has GPIO, but no pin is documented as reachable without opening the
robot. The robot does have a **USB-C output** on its controller board, and an internal USB hub
with free ports. The hub chip (FE1.1s) almost certainly can't switch port power from software,
so "just switch a USB port" is out. Options, best first:
- (a) **USB microcontroller (recommended).** A tiny board (RP2040-Zero or ESP32-C3 "super mini",
  about 3–4 EUR) plugged into the robot's USB port. It gets 5 V from USB and switches the laser
  through one small transistor (or wires across the laser's button). The app sends "on/off"
  over the USB serial link. Its firmware also has a **watchdog**: the laser goes off by itself
  if the app stops talking to it for half a second, even if the app or the robot crashes. The
  cost is a thin USB cable running from the base up to the head (it needs some slack for head
  and body movement).
- (b) **WiFi microcontroller on the head, no cable.** The same board running on a small battery
  next to the laser, controlled over WiFi. There's no cable through the moving joints, but you
  have to charge it and there's slightly more delay (still under 50 ms).
- (c) **Smart plug / smart USB socket through Home Assistant.** No soldering, but slow (about
  0.5–1 s), only on/off, and no watchdog.
- (d) **Robot GPIO directly.** Only possible by opening the robot and finding a free pad on the
  controller board. Not recommended (there's no documented header and it risks the warranty).
Research, 2026-12-05 (the user asked for a ready-made "USB laser you switch from software", to put on the head):
- **A ready-made USB laser with software on/off** exists only as lab equipment (e.g. Edmund
  Optics "USB controlled laser diodes"). Those are 10–50 mW (Class 3B), too strong for a cat
  toy, and cost hundreds of euros. There's no consumer version.
- **A ready-made USB light with software control** does exist as LEDs (blink(1), BlinkStick,
  busylights; Python libraries, work on Linux), but an LED makes a wide glow, not a small sharp
  dot, so cats won't chase it the same way.
- **Closest to plug-and-play: a USB relay stick (LCUS-1 type, CH340 chip, about 3–5 EUR,
  roughly 50×25 mm)** plus the existing 3 EUR laser. The robot already has the CH340 driver
  (`ch341.ko`) and pyserial 3.5 in `/venvs/apps_venv`. On/off is 4 bytes over serial at 9600
  baud (`A0 01 01 A2` / `A0 01 00 A1`). Wiring with no soldering: hold the laser button down
  (tape or zip tie), and connect the relay's two screw terminals (COM/NO) in series with the
  battery using a thin "battery interrupter" strip (two pieces of copper tape on a sliver of
  plastic, slid between two cells). It fails safe: if USB or the robot loses power, the relay
  opens and the laser goes off. The downsides: the relay clicks audibly, and there's no
  hardware watchdog (if the app hangs while it's on, the laser stays on), so the app needs a
  software failsafe.
- Connector: LCUS-1 boards have a USB-A plug, but the robot's port is USB-C, so either get a
  USB-C relay variant or use a small USB-C (male) to USB-A (female) adapter.
- Where to buy (checked in the user's Chrome on 2026-12-05, delivery to NL):
  - **Fastest: Otronic (NL), "Hoge Kwaliteit 1 Kanaals 5V Usb Relaismodule", EUR 8.45**, plus
    EUR 4.55 shipping (24 h letterbox parcel) or EUR 3.70 (48 h). Order before 15:00 and it ships
    the same day; delivery on Dec 8. This is the **HID type** (not CH340 serial): on Linux it's
    driven with `usbrelay` or Python `hid`, and the robot needs a udev rule for hidraw access
    (one sudo step). USB-A plug, so you need a USB-C to USB-A adapter (Otronic doesn't sell one).
    https://www.otronic.nl/nl/hoge-kwaliteit-1-kanaals-5v-usb-relaismodule
  - **Cheapest: AliExpress, "TYPE-C versie LCUS-1 DC USB relaismodule", EUR 1.89** plus EUR 5.37
    shipping (EUR 7.26 total), delivery Dec 12–22. It has a USB-C plug, so it fits the robot
    directly, and it's the serial type (it should be CH340, but the listing doesn't say).
    https://nl.aliexpress.com/item/1005008242802296.html
  - TinyTronics (checked after the user passed the bot check): no USB-controlled relay. All 58
    relay modules need pins from a microcontroller.
  - bol.com: real USB relays only from resellers at EUR 41–65 (delivery Dec 10). Not worth it.
  - Not checked: Amazon (blocked in Claude in Chrome; the user can check it themselves).
- Wiring diagram and steps: see `wiring.md`.
- **Current recommendation (2026-12-05):** the user wants everything powered from the robot,
  with no batteries, no hub and no soldering. The answer is the M5Stack AtomS3 Lite + M5Stack
  Laser TX Unit, joined by a plug-in Grove cable (TinyTronics, about EUR 18.70 with shipping).
  The laser module replaces the cat pointer. Its rated 5 mW is capped in firmware with PWM.
  Details in `wiring.md`.
Answer:

**Q3. Where will the laser be mounted** (top of the head, side, under the "chin")? 3D-printed
mount, tape, clip?
Answer: the user asked for the best position to be computed from the robot's dimensions
(2026-12-06). Result: flat on the side of the head at eye height, fixed with thin VHB foam tape
after the mounting helper says it's straight. Details and the reasons: `mounting.md`.

**Q4. The room.** Where will the robot sit (floor, table, shelf) and roughly how big is the play
area? Is the floor light or dark? (A red dot is harder to see on red/orange floors.)
Answer:

**Q5. Unattended or supervised?** Should it start games by itself whenever it sees the cat
(e.g. at most N games a day, only during certain hours), or only when you press start (antenna
or phone)?
Answer (2026-12-05, the user asked for "good and automatic"): **automatic**. The robot watches,
and when it sees the cat it starts a game by itself. Guardrails, all adjustable in the phone UI:
games of about 3–5 min, a cooldown between games (e.g. 30 min), a daily limit (e.g. 6 games),
and quiet hours (e.g. none between 23:00 and 08:00). The laser is only on while the cat is in
view. A manual start/stop (antenna press or phone) and an "auto mode off" switch stay available.

**Q6. Publishing.** The guide's default is to create the app as a **public** Hugging Face Space
right away (`--publish`), which needs a Hugging Face account and `hf auth login`. Public,
private (`--private`), or local only?
Answer:

**Q7. Environment location.** Is it OK to put the SDK reference code and example apps in
`~/reachy_mini_resources/` (permanent, about a few hundred MB), and the app itself in this folder
(`~/projects/reachy_cat`)?
Answer:

**Q8. Robot connection.** Resolved: the robot answers at 192.168.88.44 (daemon v1.15.1, all
healthy). The only thing left is SSH: it asks for a password. Please install your key once with
`ssh-copy-id -i ~/.ssh/id_rsa.pub pollen@reachy-mini.local` so I can log in without one. SSH is
needed to check the robot's USB/GPIO options for the laser (Q2) and for phase 2; phase 1 doesn't
need it.
Answer: done. Key installed, SSH works.

**Q9. Anything else?** Sounds (a "chirp" when a game starts?), a camera-shot log of games,
statistics ("the cat played 12 min today")?
Answer:
