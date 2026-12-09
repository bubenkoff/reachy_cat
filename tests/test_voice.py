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


def test_cat_sounds_are_made_and_played(tmp_path: Path, monkeypatch):
    from reachy_cat import sounds

    files = sounds.make_all(tmp_path / "s")
    assert set(files) == set(sounds.KINDS) and all(len(v) == sounds.VARIANTS for v in files.values())
    assert all(p.stat().st_size > 2000 for v in files.values() for p in v)
    assert all(kind in sounds.KINDS for kinds in sounds.CUE_SOUNDS.values() for kind in kinds)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    played = []
    v = Voice(tmp_path / "openai_key", cache_dir=tmp_path / "cache")
    v._sound_files = files
    v._play = lambda path, volume=100: played.append(path)  # type: ignore[method-assign]
    monkeypatch.setattr("threading.Thread", lambda target, args, **kw: type("T", (), {"start": lambda self: target(*args)})())
    assert v.say("chase", now=100.0, use_voice=False, use_sounds=True)
    assert played and played[-1].parent == tmp_path / "s"
    assert not v.say("chase", now=200.0, use_voice=False, use_sounds=False)


def test_owner_can_play_a_sound_and_say_words(tmp_path: Path, monkeypatch):
    import pytest

    monkeypatch.delenv("OPENAI_API_KEY", raising=False)
    played = []
    v = Voice(tmp_path / "openai_key", cache_dir=tmp_path / "cache")
    v._play = lambda path, volume=100: played.append(path)  # type: ignore[method-assign]
    monkeypatch.setattr("threading.Thread", lambda target, args, **kw: type("T", (), {"start": lambda self: target(*args)})())
    v.play_sound("bell")
    assert played and played[-1].name.startswith("bell_")
    with pytest.raises(ValueError):
        v.play_sound("dog")
    with pytest.raises(RuntimeError):  # no key
        v.speak("Фенька, я скоро буду")
    monkeypatch.setattr("reachy_cat.voice.make_loud", lambda src, dst: __import__("shutil").copy(src, dst))  # soundfile is robot-only
    monkeypatch.setattr(v, "_tts", lambda lang, text, raw: raw.parent.mkdir(parents=True, exist_ok=True) or __import__("shutil").copy(played[-1], raw))
    v.speak("Фенька, я скоро буду")
    assert played[-1].name.endswith(".loud.wav")
