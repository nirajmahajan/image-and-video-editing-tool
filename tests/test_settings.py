import dataclasses
from pathlib import Path

from app.core.settings import FrameStyle, Mode, Settings, settings_hash

LINES = ("© RVM", "Pune, Maharashtra", "8 Aug 2024")


def test_settings_hash_stable():
    assert settings_hash(Settings(), LINES) == settings_hash(Settings(), LINES)


def test_settings_hash_sensitive_to_output():
    base = settings_hash(Settings(), LINES)
    assert settings_hash(Settings(), ("© Someone", *LINES[1:])) != base
    assert settings_hash(Settings(frame=FrameStyle(kind="mat")), LINES) != base
    assert settings_hash(Settings(pass_mark=85), LINES) != base
    assert settings_hash(Settings(remove_gps=True), LINES) != base


def test_settings_hash_ignores_what_does_not_shape_output():
    base = settings_hash(Settings(), LINES)
    assert settings_hash(Settings(out_root=Path("/elsewhere")), LINES) == base
    assert settings_hash(Settings(online_places=True, home_country="IN"), LINES) == base
    assert settings_hash(Settings(manual_step=10), LINES) == base


def test_settings_hash_mode_fields():
    manual = Settings(mode=Mode.MANUAL, manual_step=10)
    assert settings_hash(manual, LINES) != settings_hash(dataclasses.replace(manual, manual_step=11), LINES)
    assert settings_hash(manual, LINES) == settings_hash(dataclasses.replace(manual, pass_mark=80), LINES)
