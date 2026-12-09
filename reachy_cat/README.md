---
title: Reachy Cat
emoji: 🐱
colorFrom: yellow
colorTo: red
sdk: static
pinned: false
short_description: Reachy Mini plays laser-dot games with your cat
tags:
 - reachy_mini
 - reachy_mini_python_app
---

# Reachy Cat

Reachy Mini plays with your cat. It watches for the cat with its head camera, switches on a small
laser mounted on its head, and moves the red dot across the floor like prey: darting, pausing,
creeping, wiggling, hiding, and escaping when the cat pounces.

## What you need

- Reachy Mini (Wireless or Lite).
- A laser on the head, switched by the app. Tested design: an **M5Stack AtomS3 Lite** with an
  **M5Stack Laser TX Unit** on its Grove cable, plugged into the robot's USB port. Firmware and
  wiring are in the project repository (`firmware/atoms3_laser`). Without a laser the app runs
  with a virtual one, so you can try it first.

## Putting the laser on and aiming it

The laser goes flat on the **side of the head at eye height**, lens forward, its front end
13.5 mm behind the front face. The project repository's `mounting.md` has the exact spot,
drawings, and why it goes there. Then, on the phone page (card *Laser aim*):

1. **Mounting helper**: the robot blinks the laser at the floor and tells you, in millimetres,
   which way to nudge the laser ("turn the front end 1.7 mm toward the robot's right"), until it
   says *good*. Then fix it for good.
2. **Calibrate** (about 30 s): the robot looks at 9 spots on the floor and finds the dot in the
   camera picture at each one, by switching the laser off and on and comparing the pictures. From
   that it works out exactly where the beam goes, so the dot lands within about 1 cm of where the
   game aims it. It pauses whenever the cat or a person is in view.
3. **Test aim** (optional): tap the floor in the live picture, and the dot goes there.

During games it keeps checking: each time the laser comes on it compares where it aimed with where
the camera sees the dot. If the laser has been knocked, it recalibrates by itself when the room is
clear (can be switched off). Calibrate again after changing the robot's height (table vs floor).

## How it plays

- Games start by themselves when the cat shows up, or from **Play now** on the phone page, or by
  pushing one of the robot's antennas.
- Built-in limits: 4-minute games, 30 minutes rest between games, 6 games a day, quiet hours
  23:00–08:00. All adjustable on the page; automatic games can be switched off.
- Pushing an antenna during a game stops it.

## Safety

- The laser is lit for the whole game, so the cat sees a steady dot. It goes off when the game
  ends (no cat seen for 15 s) and whenever the beam would not hit the floor.
- The dot is always aimed at the floor, at least 10° below horizontal, and the measured head must be
  tilted down and on aim. The dot's path keeps ~30 cm from the cat and away from the beam passing
  over its head (cats are modelled as a 25 cm × 40 cm cylinder), but by the owner's choice that no
  longer switches the laser off. The dot stays at least 50 cm from the robot so the cat doesn't
  pounce at it.
- The laser's brightness is capped at 20% duty (about 1 mW average), and the board switches the
  laser off on its own if the robot stops talking to it for half a second.
- Still: never let anyone look into the laser, and end every session by letting the cat "catch"
  something real (a toy or a treat). Laser-only play can frustrate some cats.

## Settings page

Open the app's page from the Reachy Mini dashboard (port 8042). It shows the live camera with the
cat and the dot drawn on it, game status, laser setup (mounting helper, calibration, test aim),
and all settings: game length, rest time, games per day, quiet hours, head height above the floor
(0.177 m when the robot stands on the floor), which side the laser is on, laser brightness, and a
small manual nudge for the dot.
