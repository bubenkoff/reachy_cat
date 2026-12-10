---
name: night-detection-open-problem
description: "Real night play loses the cat (99% missed, 2026-12-10); simulation can't reproduce it; needs real dark frames"
metadata:
  node_type: memory
  type: project
  originSessionId: 613e0d1a-f6d1-4bf9-ac46-454b4fc9d8d9
  modified: 2026-12-10T03:22:33.830Z
---

On 2026-12-10 at 02:13 a real game auto-started in the dark (robot picture brightness ~16/255) and the robot saw the
cat in only 1% of 140 detection rounds. No cat/miss pictures were saved, although record_frames was on. That points
to a person (or something taken for one) in view, which blocks saving by design.

tools/simulate_play.py (real game, detector and cat sprites) can't reproduce night pictures: darkening the scenes
barely changes detection in simulation. Brightening and CLAHE didn't help; CLAHE was worse on the real video.

**Why:** the remaining real-world detection gap is low light, not distance or aiming. The far-cat zoom shipped in
d3157a1, and aiming-to-keep-the-cat-framed showed no net gain.

**How to apply:** for night detection work, get real dark play frames first. Check the "person" share in the
game-over log line before assuming missing pictures are a bug. Don't trust the simulation's absolute close-range
miss rates. See [[laser-always-on-in-play]].
