from pathlib import Path

from reachy_cat.voice import PHRASES, SOUNDS, Voice, phrases


def test_phrases_with_and_without_the_cats_name():
    assert not any("{name}" in t or "Мурчику" in t for ts in phrases("uk", "").values() for t in ts)
    named = phrases("uk", "Мурчику")
    assert any("Мурчику" in t for t in named["chase"]) and any("Мурчику" in t for t in named["seen"])
    assert set(PHRASES["uk"]) == set(PHRASES["en"])


def test_recorded_fallback_exists_for_every_cue_and_language():
    for lang, table in PHRASES.items():
        for cue in table:
            assert list((SOUNDS / lang).glob(f"{cue}_*.wav")), (lang, cue)


def test_say_rate_limit_and_key_file(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    played = []
    v = Voice(tmp_path / "openai_key", cache_dir=tmp_path / "cache")
    v._play = lambda path, volume=100: played.append(path)  # type: ignore[method-assign]
    monkeypatch.setattr("threading.Thread", lambda target, args, **kw: type("T", (), {"start": lambda self: target(*args)})())
    assert v.say("chase", now=100.0, min_gap_s=15)
    assert not v.say("chase", now=105.0, min_gap_s=15)  # too soon
    assert v.say("seen", now=105.0, min_gap_s=15)  # a greeting comes through
    assert len(played) == 2
    v.set_key("sk-test")
    assert (tmp_path / "openai_key").stat().st_mode & 0o777 == 0o600
    assert "sk-test" not in str(v.status())
