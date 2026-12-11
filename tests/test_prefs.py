import dataclasses
import json
from pathlib import Path

from app.core.settings import DEFAULT_PASS_MARK, FrameStyle, Mode, Settings, StampStyle
from app.workspace.prefs import (
    PRESETS,
    SAVED_PLACES_MAX,
    Prefs,
    apply_preset,
    load_prefs,
    preset_changed,
    save_prefs,
    settings_from_json,
    settings_to_json,
)


def test_settings_json_roundtrip():
    s = Settings(template=("{owner}", "{place} · {date}"), date_format="8 August 2024",
                 stamp=StampStyle(size_pct=3.1, corner="tl", colour=(10, 20, 30), backing=True),
                 frame=FrameStyle(kind="band", colour=(250, 240, 230), thickness_pct=2.5), resize=("long", 3072),
                 mode=Mode.MANUAL, pass_mark=88.0, manual_step=17, target_mb=4.5, lossless_png=True, use_raw=True,
                 always_develop=True, write_back_place=False, remove_gps=True, skip_already_stamped=False,
                 online_places=True, home_country="IN", copy_other_files=False, out_root=Path("/somewhere"))
    back = settings_from_json(json.loads(json.dumps(settings_to_json(s))))
    assert back == dataclasses.replace(s, out_root=None)  # the output folder belongs to one session's photos


def test_old_prefs_file_loads(tmp_path):
    (tmp_path / "prefs.json").write_text(json.dumps({
        "settings": {"mode": "manual", "manual_step": "x", "frame": {"kind": "mat", "shadow": 3}, "future": 1,
                     "use_raw": "yes"},
        "preset": "Gone", "owner": "© Me", "saved_places": ["Pune"]}), encoding="utf-8")
    p = load_prefs(tmp_path)
    assert p.settings.mode is Mode.MANUAL
    assert p.settings.manual_step is None and p.settings.use_raw is False  # unreadable values keep their defaults
    assert p.settings.frame == FrameStyle(kind="mat")
    assert (p.preset, p.owner, p.saved_places) == ("Google Photos", "© Me", ["Pune"])
    (tmp_path / "prefs.json").write_text("{not json", encoding="utf-8")
    assert load_prefs(tmp_path) == Prefs()


def test_old_default_pass_mark_moves_to_the_new_one(tmp_path):
    def loaded(data):
        (tmp_path / "prefs.json").write_text(json.dumps(data), encoding="utf-8")
        return load_prefs(tmp_path).settings.pass_mark

    assert DEFAULT_PASS_MARK == 80
    assert loaded({"settings": {"pass_mark": 90.0}}) == DEFAULT_PASS_MARK  # written by 0.1.0, where 90 was the default
    assert loaded({"settings": {"pass_mark": 86.0}}) == 86  # the user's own choice
    assert loaded({"version": 2, "settings": {"pass_mark": 90.0}}) == 90  # chosen after the default changed
    save_prefs(tmp_path, Prefs(settings=Settings(pass_mark=90.0)))
    assert load_prefs(tmp_path).settings.pass_mark == 90


def test_new_users_get_no_owner_line_and_the_old_default_one_goes(tmp_path):
    def loaded(data):
        (tmp_path / "prefs.json").write_text(json.dumps(data), encoding="utf-8")
        return load_prefs(tmp_path)

    fresh = load_prefs(tmp_path / "none yet")
    assert fresh.owner == ""
    assert fresh.settings.frame.kind == "classic" and fresh.settings.mode is Mode.AUTO
    assert loaded({"version": 2, "owner": "© RVM"}).owner == ""  # saved by 0.1.2 and before, chosen or not
    assert loaded({"version": 2, "owner": "© Vijay"}).owner == "© Vijay"
    save_prefs(tmp_path, Prefs(owner="© RVM"))
    assert load_prefs(tmp_path).owner == "© RVM"  # typed in after this version


def test_prefs_roundtrip(tmp_path):
    p = Prefs(preset="Print", owner="© RVM 2", saved_places=["Goa", "Pune"], window={"w": 1366, "h": 768})
    p.settings = apply_preset(p.settings, "Print")
    save_prefs(tmp_path, p)
    assert load_prefs(tmp_path) == p


def test_presets_apply_and_detect_change():
    for name in PRESETS:
        s = apply_preset(Settings(), name)
        assert not preset_changed(s, name)
    whatsapp = apply_preset(Settings(), "WhatsApp")
    assert whatsapp.resize == ("long", 2048) and whatsapp.mode is Mode.AUTO
    assert apply_preset(Settings(), "Archive").template == ()
    compress = apply_preset(Settings(), "Just compress")
    assert (compress.mode, compress.resize, compress.frame.kind, compress.template) == (Mode.AUTO, "none", "none", ())
    assert preset_changed(dataclasses.replace(whatsapp, frame=FrameStyle(kind="mat")), "WhatsApp")
    assert not preset_changed(dataclasses.replace(whatsapp, pass_mark=80.0), "WhatsApp")  # not a preset field


def test_saved_places_most_recent_first_capped():
    p = Prefs()
    for i in range(SAVED_PLACES_MAX + 5):
        p.remember_place(f"Place {i}")
    p.remember_place("place  3")
    assert p.saved_places[0] == "place  3" and "Place 3" not in p.saved_places
    assert len(p.saved_places) == SAVED_PLACES_MAX
    p.forget_place("PLACE 3")
    assert "place  3" not in p.saved_places
