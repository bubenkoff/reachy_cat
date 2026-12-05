# Reachy Mini Local Configuration

## Setup Status
Setup complete: NO (reachy-mini SDK, `hf` CLI and `reachy-mini-app-assistant` not installed yet;
reference apps not cloned yet; resources path not chosen yet)

## User Environment
- Robot type: Wireless (reached at `ssh pollen@reachy-mini.local`)
- OS: macOS (Darwin 24.6, x86_64), shell zsh
- Python env tool: uv 0.13.10 (system Python is 3.15: pin the venv to a version the SDK supports, e.g. 3.12)
- Resources path: TBD (default `~/reachy_mini_resources/`)
- Reference clone used so far: a throwaway copy in the session scratchpad, not permanent

## App
- Idea: "reachy_cat", play with the user's cat. A laser pointer is mounted on the head;
  the robot detects the cat with its camera, switches the laser on and plays with it.
- Flavour: Python (proposed, waiting on the user's confirmation in plan.md)
- Plan: see `plan.md` (waiting for the user's answers)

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
- `pinctrl get 2-27`: in use are I2C1 (2/3), UART3 (4/5), I2C4 (8/9), UART1 (14/15). GPIO22, 23
  and 24 read high despite a pull-down, so something on the carrier board drives them
  (shutdown/power board): don't touch them. The rest are plain inputs, but whether any reach a
  pad is unknown (no schematic or pinout in Pollen's docs). Never toggle unknown pins to test.
