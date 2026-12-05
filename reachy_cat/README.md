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

## How it plays

- Games start by themselves when the cat shows up, or from **Play now** on the phone page, or by
  pushing one of the robot's antennas.
- Built-in limits: 4-minute games, 30 minutes rest between games, 6 games a day, quiet hours
  23:00–08:00. All adjustable on the page; automatic games can be switched off.
- Pushing an antenna during a game stops it.

## Safety

- The laser is on only while a game runs **and** the cat was seen in the last 0.7 s.
- The dot is always aimed at the floor, at least 10° below horizontal, and never closer than
  ~30 cm to the cat. The app checks every beam so it never passes over the cat's head (cats are
  modelled as a 25 cm × 40 cm cylinder), and keeps the dot at least 50 cm from the robot so the
  cat doesn't pounce at it.
- The laser's brightness is capped at 20% duty (about 1 mW average), and the board switches the
  laser off on its own if the robot stops talking to it for half a second.
- Still: never let anyone look into the laser, and end every session by letting the cat "catch"
  something real (a toy or a treat). Laser-only play can frustrate some cats.

## Settings page

Open the app's page from the Reachy Mini dashboard (port 8042). It shows the live camera with the
cat and the dot drawn on it, game status, and all settings: game length, rest time, games per
day, quiet hours, head height above the floor, laser brightness and laser aim correction.
