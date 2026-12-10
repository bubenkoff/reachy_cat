# Reachy Mini Local Configuration

## Setup Status
Setup complete: YES (2026-12-05). HF CLI logged in as the user's account.
- Mac venv: `~/projects/reachy_cat/.venv` (Python 3.12.16, uv), with `reachy-mini[opencv]==1.15.1`,
  matching the robot. This is an **Intel Mac**: reachy-mini 1.15.1 pins onnxruntime==1.27.0,
  which has no macOS x86_64 wheel, so install with an override:
  `echo "onnxruntime<1.27" > ort-override.txt && VIRTUAL_ENV=.venv uv pip install "reachy-mini[opencv]==1.15.1" --override ort-override.txt`
  (resolves to onnxruntime 1.23.2). A plain `uv pip install reachy-mini` silently falls back to 1.8.4.
- Verified 2026-12-05: `ReachyMini(host="reachy-mini.local", connection_mode="network")` connects
  from the Mac in about 4 s; camera frames come over WebRTC at 1280×720.
- Resources (reference repos, gitignored): `~/projects/reachy_cat/resources/` (reachy_mini,
  reachy_mini_conversation_app, reachy_mini_dances_library, marionette, fire_nation_attacked,
  spaceship_game, reachy_mini_radio, reachy_mini_simon, hand_tracker_v2). Re-clone with the list
  in `resources/reachy_mini/skills/setup-environment.md`.
- Git: project repo https://github.com/bubenkoff/reachy_cat (created 2026-12-05, public since 2026-12-09).
- Publishing: public HF Space (made public 2026-12-09) https://huggingface.co/spaces/bubenkoff/reachy_cat
  (created by `reachy-mini-app-assistant create reachy_cat . --publish --private`).
- Repo layout: ONE git repo (GitHub). The app package lives in `reachy_cat/` (HF Space content);
  plan.md, wiring.md and agents.local.md sit at the root. The assistant's nested `reachy_cat/.git`
  was removed (its only commit was already on HF).
  Publish the app folder to the Space with git over SSH (the user's key is on HF, verified
  2026-12-05): `git subtree push --prefix reachy_cat hf main` (remote `hf` =
  git@hf.co:spaces/bubenkoff/reachy_cat). The first push was a one-time force push replacing the
  assistant's scaffold commits; the Space now mirrors `reachy_cat/`, including HF's
  `.gitattributes`. Push to GitHub separately: `git push origin main`.
  Validate with `.venv/bin/reachy-mini-app-assistant check reachy_cat`.
- Simulator: `.venv` has the `[mujoco]` extra. Motion works headless
  (`.venv/bin/python -m reachy_mini.daemon.app.main --sim --headless --scene minimal`), but the
  virtual camera is rendered **only with the GUI**: `.venv/bin/mjpython -m reachy_mini.daemon.app.main --sim`.
  The SDK connects to it with `connection_mode="localhost_only"` (the real robot is reached with "network").

## User Environment
- Robot type: Wireless (reached at `ssh pollen@reachy-mini.local`)
- OS: macOS (Darwin 24.6, x86_64), shell zsh
- Python env tool: uv 0.13.10 (system Python is 3.15; the venv uses 3.12, the same as the robot)
- Resources path: ~/projects/reachy_cat/resources/ (user's choice, gitignored)

## App
- Idea: "reachy_cat", play with the user's cat. A laser pointer is mounted on the head;
  the robot detects the cat with its camera, switches the laser on and plays with it.
- Flavour: Python app (created 2026-12-05)
- Plan: see `plan.md`. The user said to build against the simulator until the laser hardware arrives. Games start automatically (with guardrails), per the user, 2026-12-05.
- Status 2026-12-06: app built and run against the simulator (headless sim, simulated cat). Modules in
  `reachy_cat/reachy_cat/`: `game.py` (pure play logic, unit-tested), `perception.py` (camera → cat on
  the floor, `FakeCat`, preview/map), `geometry.py`, `detector.py` (NanoDet, cat class), `laser.py`,
  `config.py` (settings + play log in `~/.config/reachy_cat`), `web.py`, `main.py` (50 Hz loop).
  Tests: `.venv/bin/python -m pytest -q tests` (set `REACHY_CAT_TEST_IMAGE` to a cat photo for the
  detector test). Firmware: `firmware/atoms3_laser/` (MicroPython).
- Running on this Mac: `.venv/bin/python -m reachy_mini.daemon.app.main --sim --headless`, then
  `REACHY_CAT_MEDIA_BACKEND=no_media .venv/bin/python -m reachy_cat.main`; page at
  http://localhost:8042; turn on "simulated cat" there. The GUI sim (mjpython) can't start its
  WebRTC media pipeline here ("no codec"), so the app gets no camera frames in the sim and shows
  a top-down map instead. The real camera path is untested until it runs on the robot.
- Play-area facts that shaped the game: head 0.177 m above the floor (on the floor) with a
  10° minimum tilt reaches only about 1.0 m; the dot stays within a 25° cone of the cat's bearing (40° lure cone)
  so the cat stays in the camera picture, and at least 0.5 m from the robot.
- Laser aim (2026-12-06; the user asked for easy calibration, help placing the laser, and the exact
  spot computed from the robot's dimensions): `aiming.py` (laser = a line in the head frame; aim
  at a floor point), `dot.py` (find the dot by laser off/on picture difference), `calibration.py`
  (procedures driven by the control loop: `MountHelper`, `Calibrate` (9 spots, line fit), `AimTest`;
  plus `AimMonitor`, the live check during games), `simcam.py` (simulated camera with a deliberately
  crooked laser, used when "simulated cat" is on and there's no camera). The planned mount and
  why: `mounting.md` (side face at eye height; numbers from the SDK's head meshes; head
  0.177 m above the floor). Calibration is stored in `~/.config/reachy_cat/calibration.json`.
- Game laser switch-on waits for the *measured* head pose to arrive (within 1°) and stay still
  for 0.6 s. Without that, the live check never got a still laser-off picture.
- Publishing is automatic: `.github/workflows/sync-hf-space.yml` mirrors `reachy_cat/` to the Space on push (needs the `HF_TOKEN` repo secret, which the user sets). Manual fallback: `git subtree push --prefix reachy_cat hf main`.

## Laser hardware
- Ordered by the user on 2026-12-05 (Saturday), presumably from TinyTronics: M5Stack AtomS3 Lite
  (C124) + M5Stack Laser TX Unit (U066, 650 nm, listed at 5 mW). Expected around Dec 8–10.
  Setup: robot USB-C → AtomS3 Lite; its HY2.0-4P (Grove) socket → Laser TX on the head. The
  firmware caps PWM duty (about 1 mW average) and runs a heartbeat watchdog. See `wiring.md`.

## Notes for Future Sessions
- 2026-12-05: robot reachable at `reachy-mini.local` = 192.168.88.44 (the first try failed to
  resolve, probably because it was still booting). Daemon v1.15.1, `wireless_version: true`,
  `camera_specs_name: wireless`, motors enabled, control loop ~50 Hz, no errors.
  REST API: http://192.168.88.44:8000/api (e.g. /api/daemon/status, /api/state/full).
- SSH: key auth works (`ssh pollen@reachy-mini.local`, the user ran ssh-copy-id on 2026-12-05).
- Robot system (2026-12-05): Raspberry Pi CM4 Rev 1.1, 4 cores, 3.7 GB RAM, 4.3 GB disk free,
  Debian 13 trixie aarch64. Python venvs `/venvs/apps_venv` and `/venvs/mini_daemon`, both
  Python 3.12 with reachy-mini 1.15.1, so pin the Mac venv to 3.12 too.
- Robot GPIO/USB: `pollen` is in the gpio/dialout/i2c groups, and gpioinfo/pinctrl are installed.
  Pins already in use: GPIO23 (shutdown button, gpio-shutdown-daemon), UART3 (motor bus,
  /dev/ttyAMA3), i2c4 on pins 8/9, 2 cameras on CSI. No GPIO header is documented as reachable
  from outside. USB: an internal 4-port hub (1a40:0101, FE1.1s, which is unlikely to support
  per-port power switching), with only the audio/mic board on it; the hardware doc lists a
  USB-C *output* on the CM4 board; the NFC accessory kit goes in a magnetic slot at the top of
  the head and plugs into the head's USB cable.
- USB ports (checked 2026-12-09): CM4 → one xHCI port → internal 4-port hub (1a40:0101). Port 1 =
  audio board; the AtomS3 Lite in the **base USB-C** appeared on port 2 as /dev/ttyACM0
  (303a:1001). USB2 on the head board (next to SW1 DOWNLOAD/DEBUG) is for connecting a computer
  to the robot (reflash); a device plugged into it isn't seen. SW1 must stay on DEBUG.
  On 2026-12-09 the AtomS3 still ran M5Stack's factory demo (not flashed yet; the user is
  assembling first). Flashing plan: from the robot in a separate venv `~/laser-flash`, with the
  user's OK for the downloads.
- `pinctrl get 2-27`: in use are I2C1 (2/3), UART3 (4/5), I2C4 (8/9), UART1 (14/15). GPIO22, 23
  and 24 read high despite a pull-down, so something on the carrier board drives them
  (shutdown/power board): don't touch them. The rest are plain inputs, but whether any reach a
  pad is unknown (no schematic or pinout in Pollen's docs). Never toggle unknown pins to test.

- 2026-12-09: the robot's startup app is `reachy_cat` (PUT /api/apps/startup-app; was `reachy_mini_conversation_app`). The Space sync converts sounds/pictures to LFS only on the Hugging Face copy (HF rejects plain binaries).

## Cat detector model (2026-12-10)

- Shipped model: `reachy_cat/reachy_cat/models/nanodet_416x288.onnx`, built by `tools/build_detector_model.py`
  from opencv/object_detection_nanodet (pinned revision): weights out of graph inputs, mean/std folded into
  the first conv (exact: max output diff 8e-6), input 416x288 instead of 416x416 (identical results to the original on a 288-picture test set; 416x256 was
  ~2 points worse: off the 32-px grid). On the robot: 228 -> ~115 ms at 256 rows; see below for 288.
- Compare any model with the original pipeline: `.venv/bin/python tools/eval_detector.py <pictures> --model <onnx>`.
- INT8: **tried and rejected (2026-12-10).** ~35% faster than FP32 on the robot, but no variant kept the
  accuracy. Test sets: last 40% of the owner's play video (113 frames, unseen by calibration), 288 composites
  with known cat location, 90 empty robot frames. FP32: 109 video frames with the cat, 80.6% composites,
  5 stray boxes. Best INT8 (MinMax, first+output convs in float, 90 inputs, threshold 0.22): 110 frames but
  misses 1 of FP32's, 77.8% composites, 15 stray boxes. Percentile, depthwise-in-float, neck-in-float were all
  worse; batched MinMax (`--batch`) produced a model that finds nothing. Scores drop ~0.08-0.10 uniformly
  (quantisation noise in a small net). Next step if ever needed: quantisation-aware training, or calibrate on
  the robot's own recorded `cat/` and `miss/` pictures. Percentile calibration needs ~10 GB RAM for 90 inputs.
- Game-over log line `cat detection (...)` splits misses into missed_in_view / out_of_view: decides whether the
  next step is a better model or head aiming that keeps the cat in the picture.
