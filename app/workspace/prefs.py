"""What the app remembers between runs: the last settings and preset, the owner text and the user's places."""

from __future__ import annotations

import dataclasses
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.settings import (
    DATE_FORMATS,
    DEFAULT_PASS_MARK,
    DEFAULT_TEMPLATE,
    FrameStyle,
    Mode,
    Settings,
    StampStyle,
)

PREFS_FILE = "prefs.json"
PREFS_VERSION = 3
OLD_DEFAULT_PASS_MARK = 90.0  # version 1 saved it with every setting, so a 90 there is the old default, not a choice
OLD_DEFAULT_OWNER = "© RVM"  # the owner line before version 3, saved whether chosen or not
SAVED_PLACES_MAX = 50
DEFAULT_PRESET = "Google Photos"

# Each preset sets these fields; everything else stays as the user left it.
PRESETS: dict[str, dict[str, Any]] = {
    "Google Photos": {"mode": Mode.AUTO, "resize": "none", "frame.kind": "classic", "template": DEFAULT_TEMPLATE},
    "WhatsApp": {"mode": Mode.AUTO, "resize": ("long", 2048), "frame.kind": "classic", "template": DEFAULT_TEMPLATE},
    "Just compress": {"mode": Mode.AUTO, "resize": "none", "frame.kind": "none", "template": ()},
    "Print": {"mode": Mode.UNCHANGED, "resize": "none", "frame.kind": "mat", "template": DEFAULT_TEMPLATE},
    "Archive": {"mode": Mode.UNCHANGED, "resize": "none", "frame.kind": "none", "template": ()},
}


def _get(s: Settings, key: str) -> Any:
    first, _, rest = key.partition(".")
    value = getattr(s, first)
    return getattr(value, rest) if rest else value


def _set(s: Settings, key: str, value: Any) -> Settings:
    first, _, rest = key.partition(".")
    if rest:
        value = dataclasses.replace(getattr(s, first), **{rest: value})
    return dataclasses.replace(s, **{first: value})


def apply_preset(s: Settings, name: str) -> Settings:
    for key, value in PRESETS[name].items():
        s = _set(s, key, value)
    return s


def preset_changed(s: Settings, name: str) -> bool:
    return any(_get(s, key) != value for key, value in PRESETS[name].items())


def with_caption_line(template: tuple[str, ...]) -> tuple[str, ...]:
    """The stamp's lines with a caption line after the owner's, unless some line already holds the caption."""
    if any("{caption}" in line for line in template):
        return template
    at = next((i + 1 for i, line in enumerate(template) if "{owner}" in line), 0)
    return (*template[:at], "{caption}", *template[at:])


def same_place(a: str, b: str) -> bool:
    return " ".join(a.split()).casefold() == " ".join(b.split()).casefold()


@dataclass
class Prefs:
    settings: Settings = field(default_factory=lambda: apply_preset(Settings(), DEFAULT_PRESET))
    preset: str = DEFAULT_PRESET
    owner: str = ""
    saved_places: list[str] = field(default_factory=list)  # most recent first
    window: dict[str, int] = field(default_factory=dict)

    def remember_place(self, text: str) -> None:
        self.saved_places = [text, *(p for p in self.saved_places if not same_place(p, text))][:SAVED_PLACES_MAX]

    def forget_place(self, text: str) -> None:
        self.saved_places = [p for p in self.saved_places if not same_place(p, text)]


def _plain(value: Any) -> Any:
    if isinstance(value, Mode):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, tuple | list):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    return value


def settings_to_json(s: Settings) -> dict[str, Any]:
    """Every setting except the output folder, which belongs to one session's photos."""
    data = {f.name: _plain(getattr(s, f.name)) for f in dataclasses.fields(s) if f.name != "out_root"}
    data["stamp"] = _plain(dataclasses.asdict(s.stamp))
    data["frame"] = _plain(dataclasses.asdict(s.frame))
    return data


def _rgb(value: Any) -> tuple[int, int, int]:
    r, g, b = (int(v) for v in value)
    if not all(0 <= v <= 255 for v in (r, g, b)):
        raise ValueError(value)
    return r, g, b


def _stamp(d: dict[str, Any]) -> StampStyle:
    colour = d.get("colour", "auto")
    return _style(StampStyle, d, colour=colour if colour == "auto" else _rgb(colour))


def _frame(d: dict[str, Any]) -> FrameStyle:
    return _style(FrameStyle, d, colour=_rgb(d.get("colour", FrameStyle().colour)))


def _style(cls: type, d: dict[str, Any], **converted: Any) -> Any:
    known = {f.name for f in dataclasses.fields(cls)}
    return cls(**{**{k: v for k, v in d.items() if k in known}, **converted})


def _bool(v: Any) -> bool:
    if not isinstance(v, bool):
        raise TypeError(v)
    return v


def _date_format(v: Any) -> str:
    if v not in DATE_FORMATS:
        raise ValueError(v)
    return str(v)


def _optional(convert: Any) -> Any:
    return lambda v: None if v is None else convert(v)


_CONVERT: dict[str, Any] = {
    "template": lambda v: tuple(str(x) for x in v),
    "date_format": _date_format,
    "stamp": _stamp,
    "frame": _frame,
    "resize": lambda v: "none" if v == "none" else (("long" if v[0] == "long" else "pct"), int(v[1])),
    "mode": Mode,
    "pass_mark": float,
    "manual_step": _optional(int),
    "target_mb": _optional(float),
    "home_country": _optional(str),
    **{name: _bool for name in ("lossless_png", "use_raw", "always_develop", "write_back_place", "remove_gps",
                                "skip_already_stamped", "online_places", "copy_other_files")},
}


def settings_from_json(data: dict[str, Any]) -> Settings:
    """Unknown keys are ignored and a missing or unreadable value keeps its default, so older files still load."""
    s = Settings()
    for name, convert in _CONVERT.items():
        if name in data:
            try:
                s = dataclasses.replace(s, **{name: convert(data[name])})
            except (TypeError, ValueError, IndexError, KeyError):
                continue
    return s


def load_prefs(app_dir: Path) -> Prefs:
    try:
        data = json.loads((app_dir / PREFS_FILE).read_text(encoding="utf-8"))
        return _prefs_from_json(data)
    except (OSError, ValueError, TypeError, AttributeError):
        return Prefs()


def _prefs_from_json(data: dict[str, Any]) -> Prefs:
    defaults = Prefs()
    preset = data.get("preset")
    settings = settings_from_json(data.get("settings") or {})
    if data.get("version", 1) < 2 and settings.pass_mark == OLD_DEFAULT_PASS_MARK:
        settings = dataclasses.replace(settings, pass_mark=DEFAULT_PASS_MARK)
    owner = str(data.get("owner", defaults.owner))
    if data.get("version", 1) < 3 and owner == OLD_DEFAULT_OWNER:
        owner = defaults.owner
    return Prefs(
        settings=settings,
        preset=preset if preset in PRESETS else defaults.preset,
        owner=owner,
        saved_places=[str(p) for p in data.get("saved_places", [])][:SAVED_PLACES_MAX],
        window={str(k): int(v) for k, v in (data.get("window") or {}).items()},
    )


def save_prefs(app_dir: Path, p: Prefs) -> None:
    app_dir.mkdir(parents=True, exist_ok=True)
    part = app_dir / (PREFS_FILE + ".part")
    part.write_text(json.dumps({"version": PREFS_VERSION, "settings": settings_to_json(p.settings), "preset": p.preset,
                                "owner": p.owner, "saved_places": p.saved_places, "window": p.window},
                               ensure_ascii=False, indent=1), encoding="utf-8")
    part.replace(app_dir / PREFS_FILE)
