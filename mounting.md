# Mounting the laser on Reachy Mini's head

Where the M5Stack Laser TX Unit goes, why it goes there, and how to fix it with as few tries as
possible. The numbers come from Reachy Mini's own 3D model (the SDK's head meshes and robot
description) and the unit's size (32 × 24 × 8 mm). Set them out with a ruler before you start.

Two spots work: **on top of the head** (what the demo video uses) or **flat on its side**. Pick
one, then tell the app which (*Robot & laser setup → Laser is mounted*).

## Option 1: on top of the head

![Laser on top of the head: side and top views with dimensions](docs/mounting-top.svg)

- Lying flat, the 32 × 24 mm face down, **lens end forward**, Grove socket to the back.
- **Centred left-right**, its long side along the head's centre line.
- **Front to back**: the front (lens) end about **9.5 mm behind the front face**, so the back end
  sits above the head's centre.
- The top of the shell slopes down a little towards the front, and the microphone grille is under
  the back half of the unit (Reachy Cat doesn't use the microphone). If the beam points too low,
  slip a thin shim under the front end; the mounting helper shows when it's close enough.
- Pros: nothing sticks out sideways, the cable runs straight down the back. Tested on the real
  robot: calibrates to about 0.1 cm.

## Option 2: flat on the side of the head, at eye height

![Laser on the side of the head: side and top views with dimensions](docs/mounting-side.svg)

```
  SIDE VIEW (robot's left side; the robot looks to the right →)

            ┌──────────────── head shell ────────────────┐
            │                                             │ ← top of the head
            │                 46.5 mm                     │
            │                    ↕                        │
            │    ┌──────────────────────────────┐         ║
            │    │ ▣ Grove     LASER TX     ◉ lens ═══►  ║ glasses
   back     │    └──────────────────────────────┘         ║  (front face)
            │    ←────────── 32 mm ───────────→ ←13.5mm→  ║
            │                 47 mm                       │
            │                    ↕                        │
            └─────────────────────────────────────────────┘ ← bottom of the head shell

  The unit's centre line = the height of the centres of the two eye lenses (the "glasses").
```

```
  TOP VIEW

                         front (glasses, camera)
                ┌───────────────────────────────┐
     ┌──────┐   │                               │
     │LASER │══►│ (beam goes forward, parallel  │
     └──────┘   │  to where the camera looks)   │
     8 mm thick │            head               │
     (sticks out│          150 mm wide          │
      this far) │                               │
```

- **Side**: either side works. The app assumes the robot's **left** (your right when you face the
  robot). If you use the right side, set *Laser is on the robot's right side* in the app's setup.
- **Orientation**: the long edge horizontal, the **lens end forward**, the Grove socket to the
  back, the flat 32 × 24 mm face against the head.
- **Front to back**: the unit's front end **13.5 mm behind the front face** of the head (the flat
  face the glasses sit in). Here the side of the head stops curving and is flat. The rear end is
  then 45.5 mm behind the front face.
- **Height**: the unit's centre line at the **height of the centres of the eye lenses**: 47 mm
  above the bottom edge of the head shell and 46.5 mm below the top. The unit is 24 mm tall, so
  its top edge is 12 mm above that line and its bottom edge 12 mm below.
- The unit sticks out 8 mm, so the head becomes 158 mm wide there. It bridges the 2.5 mm seam
  groove on the side of the shell; that's fine, the tape spans it.

### Why there and not elsewhere

| Place | Problem |
|---|---|
| **Side, at eye height (chosen)** | Flat enough for the whole unit. Beam parallel to the camera, about 8 cm to the side of it. Behind the camera's lens, so the unit never shows in the picture. |
| Top of the head | Works too (option 1, used in the video): the slope is small enough for the mounting helper and calibration to handle; a thin shim helps if the beam points too low. |
| Front, near the camera | The glasses and the camera fill the front face; the unit would block the view or the eyes. |
| Under the chin | Hits the body when the head looks down 35°, which the game does. |

The antennas stay at least 19 mm from the unit in every position they can turn to. The beam
starts beside the camera, so the dot appears 4–13° off the centre of the picture depending on
distance. The app expects that.

## Fixing it, step by step

1. **Focus the laser first** (it has an adjustable lens). With the unit plugged in and the app's
   test or the firmware test running, point it at a wall about 1 m away and turn the lens until
   the dot is small and sharp. Never look into it; point it away from people and pets.
2. **Stick it on temporarily** at the spot above with removable putty (Blu Tack) or a loop of
   low-tack tape, so it can still be nudged.
3. Plug in the Grove cable and run the robot with the app. On the phone page, press
   **1 · Mounting helper**. The robot looks at the floor, blinks the laser, and shows:
   - a green circle where the dot *should* land and a red ring where it *does* land, with an arrow;
   - a hint such as *"turn the front (lens) end 1.7 mm toward the robot's right and move the front
     end 1.6 mm up"*. Millimetres are measured at the lens end, keeping the back end where it is.
   It updates about once a second while you adjust. Hold the cable, not the unit, while it
   measures.
4. When it says **good** (within 4°) or **perfect** (within 1.5°), press the unit down firmly. For
   the permanent fix, use a piece of thin VHB foam tape (about 30 × 20 mm), press for 30 s, and
   check again with the mounting helper. Thin foam tape squashes a little, so a final 1 mm
   nudge before it sets is normal.
5. Press **2 · Calibrate**. The robot looks at 9 spots on the floor and blinks the laser at each
   (about 30 s; it pauses if the cat or a person walks into view). Afterwards it knows exactly
   where the beam goes, to about 1 cm on the floor, so small mounting errors don't matter.
6. Optional: switch on **Test aim**, then tap the floor in the live picture; the dot goes there
   and the app tells you how far off it landed.

The mounting helper is about getting the beam roughly parallel to the camera, so the dot stays in
the camera's view wherever the game puts it. Calibration fixes the rest. If the unit is knocked
later, the app notices during games (it compares where it aimed with where it sees the dot) and
recalibrates by itself when the room is clear (can be switched off).

## Cable route

Run the Grove cable from the socket at the back end of the unit straight back along the side of
the head, below eye height, under the antenna holder, and down the back of the head to the neck.
Leave a **loose loop at the neck**: before fixing it, move the head by hand through its full
range (looking left, right, up, down and turning the body) and check that the cable never gets
tight. From the neck it goes down to the AtomS3 Lite, which plugs into the USB-C socket at the
back of the base (not the USB2 socket inside the head; see `wiring.md`). Small
dabs of tape every few centimetres keep it flat; don't tape it across the seam between the head
and the body.

## Good to know

- The beam leaves the lens end of the unit in line with its long edge.
- The measurements come from the 3D model. A real head can differ by a millimetre or two; the
  mounting helper and calibration measure the real thing.
