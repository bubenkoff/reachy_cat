"""Closed-loop play simulation with real cat pictures and the real detector.

    python tools/simulate_play.py --cats DIR [DIR ...] [--floor PHOTO] [--games 3] [--minutes 3] [--no-zoom]

What runs is the app's own code wherever it matters:

- ``Game`` (play logic) picks the dot and the head direction, 50 times a second;
- the head follows like the control loop's speed/acceleration-limited ``smooth_step``;
- the floor is a photo of a real floor (``--floor``, else ``SimCamera``'s synthetic one) laid on the floor
  plane and seen through the Wireless camera's real lens from the head's actual pose;
- the cat is ``FakeCat`` (wanders up to ``--roam-m``, stalks and pounces at the dot), drawn as a **real cat
  picture**: sprites cut out of photos/video frames (``--cats``; the detector finds the cat, GrabCut cuts it
  out; cached in ~/.cache/reachy_cat/sim_sprites), scaled to a 28 cm tall cat at its distance, blurred
  ones while it runs, with motion blur while the head turns;
- ``CatDetector`` (the shipped model) looks at a picture 8 times a second through ``Perception._detect``
  (zoom included, unless ``--no-zoom``), and its result reaches the game after the robot's measured delay,
  so the "seen / missed in view / out of view" numbers are the ones the robot logs.

Because the simulation knows where the cat really is, it also reports what the robot can't: how often the
cat really was in the picture, and how often the detector found it then, by distance, size, picture edge,
head and cat motion. ``--save DIR`` writes some pictures (and the misses) to look at.

Limits: a sprite is a flat photo (mostly seen from above) standing upright, and the room behind it is a plain
wall, so close-range misses are partly the simulation's; and it can't make real night pictures. Use it to
compare variants on the same seeds, not as the robot's absolute numbers.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "reachy_cat"))

from reachy_cat import aiming, geometry  # noqa: E402
from reachy_cat.config import Settings, Store  # noqa: E402
from reachy_cat.detector import COCO_CAT, CatDetector  # noqa: E402
from reachy_cat.game import CatObs, Game, State  # noqa: E402
from reachy_cat.perception import FakeCat, Perception  # noqa: E402
from reachy_cat.simcam import SimCamera, sim_camera_model  # noqa: E402

CAT_HEIGHT_M = 0.28  # a sitting/standing cat, floor to ear tips
TICK_S = 0.02
DETECT_HZ = 8.0
DETECT_DELAY_S = 0.25  # picture age when the result reaches the game: camera ~0.1 s + detection ~0.13 s (robot)
CACHE = Path.home() / ".cache" / "reachy_cat" / "sim_sprites"


# --- cat sprites ------------------------------------------------------------------------------------


@dataclass
class Sprite:
    rgba: np.ndarray  # BGRA, tight around the cat
    foot: tuple[float, float]  # where it stands, in sprite pixels (bottom centre of the box)
    blur: float  # how blurred the source is (variance of the Laplacian; low = motion blur)


def cut_sprites(folders: list[Path], max_per_source: int = 400) -> list[Sprite]:
    """Cats cut out of pictures: the detector finds the box, GrabCut separates the cat from the floor."""
    CACHE.mkdir(parents=True, exist_ok=True)
    det = CatDetector(score_threshold=0.5)
    sprites: list[Sprite] = []
    for folder in folders:
        files = sorted(p for p in folder.rglob("*") if p.suffix.lower() in (".jpg", ".jpeg", ".png"))[:max_per_source]
        for p in files:
            key = CACHE / f"{folder.name}_{p.stem}.png"
            meta = key.with_suffix(".json")
            if key.exists() and meta.exists():
                m = json.loads(meta.read_text())
                sprites += [Sprite(cv2.imread(str(key), cv2.IMREAD_UNCHANGED), tuple(m["foot"]), m["blur"])] if m["ok"] else []
                continue
            img = cv2.imread(str(p))
            ok = False
            if img is not None:
                cats = [d for d in det.detect(img, (COCO_CAT,))]
                if cats:
                    d = cats[0]
                    x1, y1, x2, y2 = (int(v) for v in (d.x1, d.y1, d.x2, d.y2))
                    if (x2 - x1) > 40 and (y2 - y1) > 40:
                        # GrabCut on the box plus a margin of floor around it (the whole frame is slow).
                        m = max(x2 - x1, y2 - y1) // 3
                        X1, Y1 = max(0, x1 - m), max(0, y1 - m)
                        X2, Y2 = min(img.shape[1], x2 + m), min(img.shape[0], y2 + m)
                        roi = np.ascontiguousarray(img[Y1:Y2, X1:X2])
                        mask = np.zeros(roi.shape[:2], np.uint8)
                        bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
                        cv2.grabCut(roi, mask, (x1 - X1, y1 - Y1, x2 - x1, y2 - y1), bgd, fgd, 4, cv2.GC_INIT_WITH_RECT)
                        fg = np.where((mask == cv2.GC_FGD) | (mask == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
                        crop = img[y1:y2, x1:x2]
                        a = cv2.GaussianBlur(fg[y1 - Y1:y2 - Y1, x1 - X1:x2 - X1], (5, 5), 0)
                        if a.mean() > 40:  # GrabCut kept a real part of the box
                            rgba = np.dstack([crop, a])
                            blur = float(cv2.Laplacian(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), cv2.CV_64F).var())
                            cv2.imwrite(str(key), rgba)
                            sprites.append(Sprite(rgba, ((x2 - x1) / 2, float(y2 - y1)), blur))
                            ok = True
            meta.write_text(json.dumps({"ok": ok, "foot": list(sprites[-1].foot) if ok else None,
                                        "blur": sprites[-1].blur if ok else 0.0}))
    return sprites


# --- the world --------------------------------------------------------------------------------------


class World:
    """Renders what the head camera sees: a real wooden floor, and the cat as a real picture."""

    def __init__(self, sprites: list[Sprite], rng: random.Random, floor: np.ndarray | None = None,
                 floor_m: float = 0.8, width: int = 1280, height: int = 720):
        self.cam = sim_camera_model(width, height)
        self.simcam = SimCamera(self.cam, noise=0.0, seed=rng.randrange(1 << 30))
        self.rng = rng
        self.floor = floor  # a photo of the floor, ``floor_m`` wide, mirror-tiled over the room
        self.floor_ppm = floor.shape[1] / floor_m if floor is not None else 0.0
        self.light = rng.uniform(0.6, 1.2)  # how bright the room is this game
        self.floor_offset = (rng.uniform(0, 5), rng.uniform(0, 5))
        self._rays = self.simcam._rays.astype(np.float32)
        self._light_lut = np.clip(np.arange(256) * self.light, 0, 255).astype(np.uint8)
        nrng = np.random.default_rng(rng.randrange(1 << 30))
        self._noise = [nrng.normal(0, 3.0, (height, width, 3)).astype(np.int16) for _ in range(4)]
        blur_cut = float(np.median([s.blur for s in sprites]))
        self.sharp = [s for s in sprites if s.blur >= blur_cut] or sprites
        self.blurred = [s for s in sprites if s.blur < blur_cut] or sprites
        self.sprite = rng.choice(self.sharp)
        self.sprite_blurred = False
        self.flip = False

    def pick_sprite(self, speed: float) -> None:
        """A new pose now and then; blurred pictures while the cat runs."""
        self.sprite_blurred = speed > 0.6
        pool = self.blurred if self.sprite_blurred else self.sharp
        self.sprite, self.flip = self.rng.choice(pool), self.rng.random() < 0.5

    def _floor_image(self, pose: np.ndarray, floor_z: float) -> np.ndarray:
        """The floor photo laid on the floor plane, seen from the head camera (bilinear, mirror-tiled)."""
        cam = self.cam
        T_wc = geometry.camera_pose(pose)
        rays = self._rays @ T_wc[:3, :3].T.astype(np.float32)
        o = T_wc[:3, 3].astype(np.float32)
        rz = rays[:, 2]
        on_floor = rz < -1e-6
        t = np.where(on_floor, (floor_z - o[2]) / np.where(on_floor, rz, -1.0), 0.0).astype(np.float32)
        on_floor &= t < 8.0
        H, W = self.floor.shape[:2]
        ppm = np.float32(self.floor_ppm)

        def mirror(v: np.ndarray, n: int) -> np.ndarray:  # ... 0 1 2 .. n-1 n-1 .. 1 0 0 1 ...
            v = np.mod(v, 2 * n)
            return (n - 0.5) - np.abs(v - n + 0.5)

        mx = mirror((o[0] + t * rays[:, 0] + self.floor_offset[0]) * ppm, W).reshape(cam.height, cam.width)
        my = mirror((o[1] + t * rays[:, 1] + self.floor_offset[1]) * ppm, H).reshape(cam.height, cam.width)
        img = cv2.remap(self.floor, mx.astype(np.float32), my.astype(np.float32), cv2.INTER_LINEAR)
        img[~on_floor.reshape(cam.height, cam.width)] = (150, 160, 170)  # wall
        return img

    def render(self, pose: np.ndarray, floor_z: float, cat_xy: np.ndarray, head_speed_dps: float) -> np.ndarray:
        if self.floor is not None:
            img = self._floor_image(pose, floor_z)
        else:
            img = np.clip(self.simcam.render(pose, floor_z, laser_on=False), 0, 255).astype(np.uint8)
        base = self.simcam.project(pose, np.array([cat_xy[0], cat_xy[1], floor_z]))
        top = self.simcam.project(pose, np.array([cat_xy[0], cat_xy[1], floor_z + CAT_HEIGHT_M]))
        if base is not None and top is not None:
            s = self.sprite
            h_px = max(4.0, base[1] - top[1])
            k = h_px / s.rgba.shape[0]
            if 4 <= k * s.rgba.shape[1] < 3 * self.cam.width:
                spr = cv2.resize(s.rgba, (max(1, int(s.rgba.shape[1] * k)), max(1, int(s.rgba.shape[0] * k))),
                                 interpolation=cv2.INTER_AREA)
                if self.flip:
                    spr = spr[:, ::-1]
                x0 = int(round(base[0] - spr.shape[1] / 2))
                y0 = int(round(base[1] - spr.shape[0]))
                self._paste(img, spr, x0, y0)
        if head_speed_dps > 30:  # the camera smears while the head turns fast (~33 ms exposure)
            n = int(min(25, head_speed_dps * 0.033 * self.cam.K[0, 0] / 57.3))
            if n >= 3:
                img = cv2.blur(img, (n, 1))
        img = cv2.LUT(img, self._light_lut)  # how bright the room is
        noisy = img.astype(np.int16) + self._noise[self.rng.randrange(len(self._noise))]  # sensor noise
        return np.clip(noisy, 0, 255).astype(np.uint8)

    @staticmethod
    def _paste(img: np.ndarray, spr: np.ndarray, x0: int, y0: int) -> None:
        H, W = img.shape[:2]
        h, w = spr.shape[:2]
        xa, ya, xb, yb = max(0, x0), max(0, y0), min(W, x0 + w), min(H, y0 + h)
        if xa >= xb or ya >= yb:
            return
        part = spr[ya - y0:yb - y0, xa - x0:xb - x0]
        a = part[..., 3:4].astype(np.float32) / 255.0
        img[ya:yb, xa:xb] = (a * part[..., :3] + (1 - a) * img[ya:yb, xa:xb]).astype(np.uint8)

    def in_picture(self, pose: np.ndarray, floor_z: float, cat_xy: np.ndarray) -> bool:
        """Is any part of the (28 cm tall, ~40 cm long) cat inside the picture?"""
        for dz in (0.0, CAT_HEIGHT_M / 2, CAT_HEIGHT_M):
            p = self.simcam.project(pose, np.array([cat_xy[0], cat_xy[1], floor_z + dz]))
            if p is not None and 0 <= p[0] < self.cam.width and 0 <= p[1] < self.cam.height:
                return True
        return False


class RoamingCat(FakeCat):
    """``FakeCat``, but its wanders reach ``roam_m`` from the robot (FakeCat's own reach 1.5 m)."""

    def __init__(self, rng: random.Random, roam_m: float):
        super().__init__(rng)
        self.roam_m = roam_m

    def step(self, now: float, dt: float, dot_xy, laser_on: bool) -> None:  # type: ignore[no-untyped-def]
        before = self.target.copy()
        super().step(now, dt, dot_xy, laser_on)
        if not self.pouncing and 0.2 <= self.speed <= 0.5 and not np.array_equal(before, self.target):
            r = float(np.hypot(*self.target))  # a new wander target, 0.6-1.5 m: stretch to 0.6-roam_m
            self.target = self.target * (0.6 + (r - 0.6) * (self.roam_m - 0.6) / 0.9) / r


# --- one game ---------------------------------------------------------------------------------------


def play(store: Store, detector: CatDetector, sprites: list[Sprite], seconds: float, seed: int,
         save: Path | None = None, floor: np.ndarray | None = None, roam_m: float = 1.5) -> dict:
    from reachy_cat.main import smooth_step  # the control loop's head motion (imports the SDK)

    rng = random.Random(seed)
    np.random.seed(seed)
    s = store.settings
    world = World(sprites, rng, floor)
    game = Game(store, random.Random(seed))
    perc = Perception(mini=None, store=store)
    cat = RoamingCat(random.Random(seed + 1), roam_m)
    cat.xy = np.array([rng.uniform(0.6, roam_m - 0.1), rng.uniform(-0.6, 0.6)])
    yaw = yaw_v = pitch = pitch_v = 0.0
    pending: list[tuple[float, CatObs | None]] = []  # detection results on their way to the game
    visible_to_game: CatObs | None = None
    last_detect = -1.0
    last_sprite = 0.0
    truth: Counter[str] = Counter()
    game.request_start(0.0)  # "Play now"; with non-stop on it keeps playing while the cat is around
    t = 0.0
    from reachy_cat import game as game_mod
    prev_yaw, prev_pitch = 0.0, 0.0
    while t < seconds:
        cmd = game.tick(t, game_mod.dt.datetime(2026, 12, 10, 14, 0), visible_to_game, s)
        yaw, yaw_v = smooth_step(yaw, yaw_v, cmd.yaw_deg, TICK_S)
        pitch, pitch_v = smooth_step(pitch, pitch_v, cmd.pitch_deg, TICK_S)
        pose = np.eye(4)
        pose[:3, :3] = aiming.head_rotation(yaw, pitch)
        head_speed = math.hypot(yaw - prev_yaw, pitch - prev_pitch) / TICK_S
        prev_yaw, prev_pitch = yaw, pitch
        dot = cmd.dot_xy if cmd.laser_on else None
        before = cat.xy.copy()
        cat.step(t, TICK_S, dot, dot is not None)
        speed = float(np.linalg.norm(cat.xy - before)) / TICK_S
        if t - last_sprite > rng.uniform(1.5, 4.0) or (speed > 0.6 and not world.sprite_blurred):
            world.pick_sprite(speed)
            last_sprite = t

        if t - last_detect >= 1.0 / DETECT_HZ:
            last_detect = t
            img = world.render(pose, s.floor_z, cat.xy, head_speed)
            really_in = world.in_picture(pose, s.floor_z, cat.xy)
            base = world.simcam.project(pose, np.array([cat.xy[0], cat.xy[1], s.floor_z]))
            top = world.simcam.project(pose, np.array([cat.xy[0], cat.xy[1], s.floor_z + CAT_HEIGHT_M]))
            cat_px = (base[1] - top[1]) if base is not None and top is not None else 0.0
            dist = float(np.hypot(*cat.xy))
            edge = base is not None and not (0.1 * world.cam.width < base[0] < 0.9 * world.cam.width
                                             and top is not None and top[1] > 0 and base[1] < world.cam.height)
            before_vis = perc.visibility()
            perc._detect(detector, img, pose, world.cam, s, now=t)
            after = perc.visibility()
            found = any(after.get(k, 0) > before_vis.get(k, 0) for k in ("seen",))
            truth["rounds"] += 1
            truth["cat_in_picture"] += really_in
            truth["found_when_in_picture"] += really_in and found
            truth["found_when_out"] += (not really_in) and found
            if really_in:  # why missed: by size, edge, head speed, running cat
                size = "a<60px" if cat_px < 60 else "b60-120px" if cat_px < 120 else "c>120px"
                band = "<1m" if dist < 1.0 else "1-1.5m" if dist < 1.5 else "1.5-2m" if dist < 2.0 else ">2m"
                for key in (f"dist:{band}", f"size:{size}", f"edge:{edge}", f"head:{'turning' if head_speed > 30 else 'still'}",
                            f"cat:{'running' if speed > 0.6 else 'slow'}"):
                    truth[f"n|{key}"] += 1
                    truth[f"hit|{key}"] += found
            if save is not None and (truth["rounds"] % 15 == 0 or (really_in and not found and truth["rounds"] % 3 == 0)):
                save.mkdir(parents=True, exist_ok=True)
                shot = img.copy()
                if base is not None:
                    cv2.circle(shot, (int(base[0]), int(base[1])), 5, (0, 255, 255), -1)
                if perc._det is not None and found:
                    d = perc._det
                    cv2.rectangle(shot, (int(d.x1), int(d.y1)), (int(d.x2), int(d.y2)), (0, 220, 0), 2)
                cv2.putText(shot, f"{'FOUND' if found else 'missed' if really_in else 'out'} {dist:.2f}m {cat_px:.0f}px",
                            (8, 20), cv2.FONT_HERSHEY_SIMPLEX, 0.55, (255, 255, 255), 2)
                cv2.imwrite(str(save / f"s{seed}_{truth['rounds']:05d}.jpg"), shot)
            pending.append((t + DETECT_DELAY_S, perc.latest_cat()))
        while pending and pending[0][0] <= t:
            visible_to_game = pending.pop(0)[1]
        truth["ticks"] += 1
        truth["playing"] += game.state == State.PLAYING
        t += TICK_S
    vis = perc.visibility()
    return {"robot_log": dict(vis), "truth": dict(truth)}


def report(results: list[dict]) -> None:
    vis, tru = Counter(), Counter()
    for r in results:
        vis.update(r["robot_log"])
        tru.update(r["truth"])
    n = sum(vis.get(k, 0) for k in ("seen", "missed_in_view", "out_of_view")) or 1
    print("What the robot would log (detection rounds while a cat is expected):")
    for k in ("seen", "missed_in_view", "out_of_view"):
        print(f"  {k:15s} {100 * vis.get(k, 0) / n:5.1f}%")
    if vis.get("zoomed"):
        print(f"  (found only by zooming in: {100 * vis['zoomed'] / n:4.1f}%)")
    r = tru["rounds"] or 1
    inside = tru["cat_in_picture"] or 1
    print("Truth (the simulation knows where the cat is):")
    print(f"  cat really in the picture: {100 * tru['cat_in_picture'] / r:5.1f}% of detection rounds")
    print(f"  detector found it then:    {100 * tru['found_when_in_picture'] / inside:5.1f}%")
    print(f"  game running:              {100 * tru['playing'] / max(1, tru['ticks']):5.1f}% of the time")
    print("Found when in the picture, by condition (share of rounds in the picture):")
    for key in sorted(k[2:] for k in tru if k.startswith("n|")):
        n_, h = tru[f"n|{key}"], tru[f"hit|{key}"]
        print(f"  {key:22s} found {100 * h / n_:5.1f}%   ({100 * n_ / inside:4.1f}% of rounds)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cats", type=Path, nargs="+", required=True, help="folders of cat pictures to cut sprites from")
    ap.add_argument("--games", type=int, default=4)
    ap.add_argument("--minutes", type=float, default=3.0)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--save", type=Path, help="write a few rendered pictures here, to look at")
    ap.add_argument("--floor", type=Path, help="a photo of the floor (cropped to floor only), laid over the room")
    ap.add_argument("--floor-m", type=float, default=0.8, help="how many metres of floor the --floor photo is wide")
    ap.add_argument("--roam-m", type=float, default=2.5, help="how far from the robot the cat wanders")
    ap.add_argument("--no-zoom", action="store_true", help="switch off the second, zoomed-in look for a far cat")
    args = ap.parse_args()
    if args.no_zoom:
        Perception._zoom_region = lambda self, *a: None  # type: ignore[method-assign]
    sprites = cut_sprites(args.cats)
    print(f"{len(sprites)} cat sprites")
    import tempfile

    detector = CatDetector()
    floor = cv2.imread(str(args.floor)) if args.floor else None
    results = []
    for g in range(args.games):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d))
            store.update_settings({"nonstop": True})
            results.append(play(store, detector, sprites, args.minutes * 60, args.seed + g, args.save, floor, args.roam_m))
        print(f"game {g + 1}: {results[-1]['robot_log']}", flush=True)
    report(results)


if __name__ == "__main__":
    main()
