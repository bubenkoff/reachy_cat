---
name: laser-test-safety
description: "Never switch the real laser on from an ad-hoc script; only through the app's gated procedures, after the measured head pose points down"
metadata:
  node_type: memory
  type: project
  originSessionId: 613e0d1a-f6d1-4bf9-ac46-454b4fc9d8d9
  modified: 2026-12-09T16:56:13.062Z
---

On 2026-12-09 an ad-hoc test script commanded the head 20° down and switched the laser on without checking the *measured* head pose. The head hadn't moved, so the laser pointed level into the room, where a person was sitting, for about 1 s (20% duty cap).

**Why:** a commanded pose is not proof the head is there. The app's procedures (`calibration.py`) wait for the measured pose and pause when a person or the cat is in view; a quick script skips all of that.

**How to apply:** switch the laser on only through the app's procedures (mounting helper, Calibrate, Test aim) or code with the same gate: measured head pitch at least `min_pitch_deg` down and nobody in view. Calibrate only with the robot standing on the surface the dot lands on. Ask the user before any laser-on step.
