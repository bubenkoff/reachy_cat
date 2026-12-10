# Reachy Cat

**Your Reachy Mini plays with your cat.** It spots the cat with its camera, puts a red laser dot on
the floor and makes it behave like prey: it darts off, freezes, creeps closer, twitches, draws
figure eights, and runs away just as the cat pounces. While they play, the robot cheers the cat on
by name, in any language you like.

![Reachy Mini playing with a cat](reachy_cat/media/demo.gif)

▶ **[Watch the full video](https://photos.app.goo.gl/1JCR9HEdfhcqc6299)**

Install it on your robot from the Hugging Face Space:
**[huggingface.co/spaces/bubenkoff/reachy_cat](https://huggingface.co/spaces/bubenkoff/reachy_cat)**

## What it does

- **Finds the cat by itself.** A small object detector runs on the robot (no cloud, no account).
  When the cat walks in, the robot says hello and a game starts.
- **Plays like prey, not like a pointer.** The dot dashes away, stops dead, sneaks back, wiggles
  on the spot and draws figure eights, squares and circles on the floor. When the cat gets close
  it runs off. It stays lit for the whole game, so the cat has time to notice it and get hooked.
- **Talks to the cat.** "Look!", "Get it!", "Almost!", and the cat's name. Built-in phrases in
  Ukrainian and English work out of the box; volume and how often it talks are settings. With an
  OpenAI API key (optional) the robot speaks any language in a natural voice, and writes new phrases
  from a description ("short and funny, for a lazy old cat").
- **Lures the cat in.** Press **Play now** and the robot starts playing straight away, even with
  no cat in sight, for as long as you set (2 minutes by default). When the cat comes, a normal game
  begins.
- **Aims itself.** A 30-second calibration finds where the laser really points, so the dot lands
  where the game wants it. During play the robot keeps checking and recalibrates if the laser
  gets knocked.
- **Knows when to stop.** Game length, rest between games, games per day and quiet hours are all
  settings. A non-stop mode is there for practice. Push an antenna to start or stop a game.

## What you need

| Part | What for |
| --- | --- |
| [Reachy Mini **Wireless**](https://hf.co/reachy-mini) | The robot. The app runs on it. |
| [**M5Stack AtomS3 Lite**](https://shop.m5stack.com/products/atoms3-lite-esp32s3-dev-kit) (SKU C124) | A tiny USB controller that switches the laser. |
| [**M5Stack Laser TX Unit**](https://shop.m5stack.com/products/laser-tx-unit) (SKU U066, Grove cable included) | The red laser module that sits on the head. |
| Thin, flexible USB-C cable, 30–50 cm | From the AtomS3 Lite to the USB-C port in the robot's base. |
| Double-sided tape or a small strap | To fix the laser on the head. |
| An OpenAI API key (optional) | A natural voice in any language. Without one, built-in phrases play. |

No soldering, no batteries: the laser plugs into the AtomS3 Lite, and the AtomS3 Lite into the
robot. The two M5Stack parts cost about $12 together; if the M5Stack shop is out of stock, look for
the same SKUs at electronics retailers (RobotShop, The Pi Hut, Mouser and others).

## Setting it up

1. **Flash the laser controller** once from your computer:
   [firmware/atoms3_laser](firmware/atoms3_laser/README.md). It keeps the laser off at power-up,
   limits its brightness to 50% (20% by default), and switches it off by itself if the robot goes quiet.
2. **Put the laser on the head**, lens forward: on top of the head (that's what the video shows)
   or flat on its side. Drawings with all measurements: [top](docs/mounting-top.svg),
   [side](docs/mounting-side.svg); the full guide is [mounting.md](mounting.md). Leave the cable a loose
   loop so the head can turn and tilt freely, and plug the AtomS3 Lite into the USB-C port in the
   robot's base.
3. **Install the app** on the robot from the
   [Hugging Face Space](https://huggingface.co/spaces/bubenkoff/reachy_cat) through the Reachy Mini
   dashboard, and start it.
4. **Open the app's page** from the dashboard (port 8042), on your phone or computer. In
   *Robot & laser setup*, set where the laser sits (top, left or right) and the head's height
   above the floor (0.177 m when the robot stands on the floor; add the table height if it's on a
   table).
5. **Calibrate** (card *Laser aim*): about 30 seconds, with nobody in front of the robot. The
   *Mounting helper* there tells you in millimetres which way to nudge the laser if it's far off.
6. **Play.** Wait for the cat, or press **Play now** to lure it. Under *Voice* you can set the cat's
   name, the language, how often the robot talks, and every phrase it says.

## Safety

- The dot always points at the floor, at least 10° below the horizon, and only while the robot's
  head is really tilted down, so the beam never sweeps across the room at eye height.
- Calibration and the aim test never switch the laser on while a person is in the camera view.
- The game steers the dot away from the cat and keeps it at least 50 cm from the robot.
- The laser runs at 20% brightness by default, capped at 50% by the firmware, and goes off within half a second if the
  app stops.
- Never let anyone look into the laser. End each session by letting the cat catch something real
  (a toy or a treat): chasing a dot it can never catch frustrates some cats.

## Repository

- [`reachy_cat/`](reachy_cat): the Reachy Mini app (also mirrored to the Hugging Face Space).
- [`firmware/atoms3_laser/`](firmware/atoms3_laser): MicroPython firmware for the laser controller.
- [`mounting.md`](mounting.md) and [`docs/`](docs): where the laser goes on the head, with drawings.
- [`tests/`](tests): game, aiming, calibration, perception and voice tests (`pytest`), with a simulated cat.
- [`tools/`](tools): rebuilds the cat detector's model for the robot (`build_detector_model.py`: a 16:9 input,
  normalisation folded in, optional INT8), compares any model with the original (`eval_detector.py`), and
  plays simulated games with the real game logic, the real detector and real cat pictures
  (`simulate_play.py`), to see how often the cat is in the picture and found.

The cat detector is [NanoDet-Plus](https://github.com/RangiLyu/nanodet) (COCO), shipped with the app
(see `reachy_cat/reachy_cat/models/NOTICE.md`). When it misses a far-away cat it just saw, it looks again
at a zoomed-in crop around where the cat should be. The built-in voice phrases are AI-generated (OpenAI text-to-speech).

## License

[MIT](LICENSE)
