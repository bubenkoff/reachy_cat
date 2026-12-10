import datetime as dt
import random

import numpy as np
import pytest

from reachy_cat import geometry
from reachy_cat.config import Settings, Store, in_quiet_hours
from reachy_cat.game import CAT_LOST_END_S, KEEP_CONE_DEG, LURE_CONE_DEG, MIN_DOT_RANGE_M, CatObs, Game, Mode, State
from reachy_cat.perception import FakeCat

NOON = dt.datetime(2026, 12, 7, 12, 0, 0)


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def run(game, settings, seconds, cat_xy=(1.0, 0.0), start=0.0, wall=NOON, cat_visible=True, dt_s=0.02):
    """Tick the game; return the commands."""
    cmds = []
    t = start
    while t < start + seconds:
        cat = CatObs(t=t, xy=np.array(cat_xy)) if cat_visible else None
        cmds.append(game.tick(t, wall + dt.timedelta(seconds=t - start), cat, settings))
        t += dt_s
    return cmds


def test_quiet_hours_wrap():
    assert in_quiet_hours(dt.datetime(2026, 1, 1, 23, 30), "23:00", "08:00")
    assert in_quiet_hours(dt.datetime(2026, 1, 1, 7, 59), "23:00", "08:00")
    assert not in_quiet_hours(dt.datetime(2026, 1, 1, 12, 0), "23:00", "08:00")
    assert in_quiet_hours(dt.datetime(2026, 1, 1, 13, 0), "12:00", "14:00")
    assert not in_quiet_hours(dt.datetime(2026, 1, 1, 13, 0), "12:00", "12:00")


def test_auto_start_after_confirmation(store):
    game = Game(store, random.Random(1))
    s = Settings()
    run(game, s, 0.5)
    assert game.state == State.WATCHING
    run(game, s, 1.0, start=0.5)
    assert game.state == State.PLAYING


def test_no_auto_start_in_quiet_hours_but_manual_works(store):
    game = Game(store, random.Random(1))
    s = Settings(quiet_start="11:00", quiet_end="13:00")
    run(game, s, 3)
    assert game.state == State.WATCHING
    assert "quiet hours" in game.status.auto_start
    game.request_start(3.0)
    run(game, s, 1.5, start=3.0)
    assert game.state == State.PLAYING


def test_auto_mode_off(store):
    game = Game(store, random.Random(1))
    run(game, Settings(auto_mode=False), 3)
    assert game.state == State.WATCHING


def test_game_ends_records_and_cooldown(store):
    game = Game(store, random.Random(2))
    s = Settings(game_minutes=0.5, cooldown_minutes=30)
    run(game, s, 2)
    assert game.state == State.PLAYING
    run(game, s, 31, start=2)
    assert game.state == State.WATCHING
    assert store.games_today(NOON) == 1
    assert "resting until" in game.auto_start_blocker(s, NOON + dt.timedelta(seconds=40))
    run(game, s, 5, start=33, wall=NOON + dt.timedelta(seconds=33))
    assert game.state == State.WATCHING  # still in cooldown


def test_daily_limit(store):
    s = Settings(max_games_per_day=1, cooldown_minutes=0)  # daily_limit is on by default
    store.record_game(NOON)
    game = Game(store, random.Random(1))
    run(game, s, 3)
    assert game.state == State.WATCHING
    assert game.status.auto_start == "daily limit reached"


def test_laser_rules_during_play(store):
    """Over a long randomized game: laser only on while playing, with the beam down at the floor."""
    game = Game(store, random.Random(3))
    s = Settings(game_minutes=3)
    cat_path = lambda t: (1.0 + 0.3 * np.sin(t / 3), 0.4 * np.sin(t / 5))  # noqa: E731
    on_ticks = 0
    t = 0.0
    while t < 170:
        cat_xy = np.array(cat_path(t))
        cmd = game.tick(t, NOON + dt.timedelta(seconds=t), CatObs(t=t, xy=cat_xy), s)
        if cmd.laser_on:
            on_ticks += 1
            assert cmd.state == State.PLAYING
            assert np.degrees(np.arctan2(-s.floor_z, np.hypot(*cmd.dot_xy))) >= s.min_pitch_deg  # beam points down
            assert abs(np.degrees(np.arctan2(cmd.dot_xy[1], cmd.dot_xy[0]))) <= s.max_yaw_deg + 4.0  # dot direction (+ the wiggle)
        t += 0.02
    assert on_ticks > 1000  # it actually played


def test_dot_stays_lit_while_the_cat_is_away_then_game_ends(store):
    game = Game(store, random.Random(4))
    s = Settings()
    run(game, s, 5)
    assert game.state == State.PLAYING
    cmds = run(game, s, 2, start=5, cat_visible=False)
    assert all(c.laser_on for c in cmds[-50:])  # a steady dot for the cat to come back to
    cmds = run(game, s, CAT_LOST_END_S, start=7, cat_visible=False)
    assert game.state == State.WATCHING
    assert not cmds[-1].laser_on


def test_stop_request(store):
    game = Game(store, random.Random(5))
    s = Settings()
    run(game, s, 3)
    assert game.state == State.PLAYING
    game.request_stop()
    cmds = run(game, s, 0.1, start=3)
    assert game.state == State.WATCHING
    assert not cmds[-1].laser_on


def test_settings_validation(store):
    with pytest.raises(Exception):
        store.update_settings({"laser_duty": 0.6})  # above the hard cap (0.5)
    with pytest.raises(Exception):
        store.update_settings({"min_pitch_deg": 0})
    s = store.update_settings({"game_minutes": 2})
    assert s.game_minutes == 2
    assert Store(store._dir).settings.game_minutes == 2  # persisted


def _bearing_gap_deg(a, b):
    d = np.arctan2(a[1], a[0]) - np.arctan2(b[1], b[0])
    return abs(np.degrees((d + np.pi) % (2 * np.pi) - np.pi))


@pytest.mark.parametrize("seed", [0, 1, 2])
def test_play_with_simulated_cat(store, seed):
    """A whole game against the simulated cat: the dot is lit nearly all the time, stays on the floor,
    and never lures the cat onto the robot."""
    game, cat = Game(store, random.Random(seed)), FakeCat(random.Random(seed + 100))
    s = Settings(game_minutes=3)
    playing = laser = 0
    t = 0.0
    while t < 190:
        cmd = game.tick(t, NOON + dt.timedelta(seconds=t), CatObs(t=t, xy=cat.xy.copy()), s)
        if cmd.state == State.PLAYING:
            playing += 1
            if cmd.laser_on:
                laser += 1
                assert np.hypot(*cmd.dot_xy) >= MIN_DOT_RANGE_M - 0.07  # (wiggle moves it 5 cm)
        cat.step(t, 0.02, cmd.dot_xy, cmd.laser_on)
        t += 0.02
    assert playing * 0.02 > 170
    assert laser / playing > 0.95


def test_nonstop_play_has_no_time_limit_rest_or_daily_limit(store):
    s = Settings(game_minutes=0.5, nonstop=True, auto_mode=False, daily_limit=False, quiet_start="00:00", quiet_end="00:00")
    game = Game(store, random.Random(3))
    cmds = run(game, s, 120)  # four times the game length
    assert game.state == State.PLAYING
    assert sum(c.mode == Mode.LAND for c in cmds[-1000:]) == 0  # never stuck in the finale
    assert sum(c.laser_on for c in cmds[-1000:]) > 300  # still playing with the laser
    assert all(c.antennas == (0.0, 0.0) for c in cmds)
    assert game.auto_start_blocker(s, NOON) is None


def test_manual_start_without_a_cat_plays_to_attract_one(store):
    s = Settings(auto_mode=False, lure_minutes=2)
    game = Game(store, random.Random(6))
    game.request_start(0.0)
    cmds = run(game, s, 100, cat_visible=False)
    assert game.state == State.PLAYING
    assert sum(c.laser_on for c in cmds) > 0.9 * len(cmds)  # the dot plays the whole time
    assert len({tuple(np.round(c.dot_xy, 2)) for c in cmds if c.dot_xy is not None}) > 100  # and moves
    run(game, s, 40, start=100, cat_visible=False)
    assert game.state == State.WATCHING  # gave up: no cat came


def test_quiet_hours_can_be_switched_off(store):
    night = dt.datetime(2026, 12, 7, 23, 30)
    game = Game(store, random.Random(1))
    assert game.auto_start_blocker(Settings(), night) is not None
    assert game.auto_start_blocker(Settings(quiet_hours=False), night) is None
