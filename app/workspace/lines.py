"""The stamp's template lines as the parts a person edits: fields and their own text, joined by a separator."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Literal

from app.core.settings import DEFAULT_TEMPLATE

FIELD_NAMES = {"owner": "Owner", "place": "Place", "date": "Date", "caption": "Caption", "camera": "Camera",
               "lens": "Lens", "exposure": "Exposure"}
SEPARATORS = ((" · ", "dot"), (", ", "comma"), (" | ", "bar"), (" – ", "dash"), ("   ", "space"))
DEFAULT_SEPARATOR = SEPARATORS[0][0]
_FIELD = re.compile(r"\{(\w+)\}")
_ONE_FIELD = re.compile(r"\{\w+\}")


@dataclass(frozen=True)
class Part:
    kind: Literal["field", "text"]
    value: str  # a field's name, or the text itself

    @property
    def label(self) -> str:
        return FIELD_NAMES.get(self.value, self.value) if self.kind == "field" else self.value


@dataclass
class Line:
    parts: list[Part] = field(default_factory=list)
    separator: str = DEFAULT_SEPARATOR

    def text(self) -> str:
        """The template line; braces typed as text are dropped, so they never read as a field."""
        pieces = [f"{{{p.value}}}" if p.kind == "field" else _plain(p.value) for p in self.parts]
        return self.separator.join(piece for piece in pieces if piece)

    @property
    def label(self) -> str:
        mark = self.separator.strip()
        return (f" {mark} " if mark else "  ").join(p.label for p in self.parts)


def _plain(text: str) -> str:
    return " ".join(_FIELD.sub("", text).replace("{", "").replace("}", "").split())


def _piece(piece: str) -> Part | None:
    """One piece between separators, if it is a field alone or text alone."""
    if _ONE_FIELD.fullmatch(piece):
        return Part("field", piece[1:-1])
    return Part("text", piece) if piece and piece == _plain(piece) else None


def parse_line(line: str) -> Line:
    """Reads a template line back into parts. Lines this module wrote come back exactly as they were."""
    for separator, _ in SEPARATORS:
        parts = [_piece(piece) for piece in line.split(separator)]
        if len(parts) > 1 and None not in parts:
            parsed = Line(parts, separator)  # type: ignore[arg-type]
            if parsed.text() == line:
                return parsed
    pieces = _FIELD.split(line)
    literals, names = pieces[0::2], pieces[1::2]
    inner = literals[1:-1]
    separator = inner[0] if inner and len(set(inner)) == 1 and inner[0] else DEFAULT_SEPARATOR
    parts: list[Part] = []
    for i, literal in enumerate(literals):
        between = 0 < i < len(literals) - 1
        if literal.strip() and not (between and literal == separator):
            parts.append(Part("text", literal.strip()))
        if i < len(names):
            parts.append(Part("field", names[i]))
    return Line(parts, separator)


def template_lines(template: tuple[str, ...]) -> list[Line]:
    return [parse_line(line) for line in template]


def template_of(lines: list[Line]) -> tuple[str, ...]:
    return tuple(text for line in lines if (text := line.text()))


def missing_default_lines(template: tuple[str, ...]) -> list[str]:
    """The default lines (owner, place, date) whose field no line of the stamp holds."""
    return [line for line in DEFAULT_TEMPLATE if not any(line in kept for kept in template)]


def with_default_line(template: tuple[str, ...], line: str) -> tuple[str, ...]:
    """The stamp with a default line put back before the first line the default order puts after it."""
    later = DEFAULT_TEMPLATE[DEFAULT_TEMPLATE.index(line) + 1:]
    at = next((i for i, kept in enumerate(template) if any(field in kept for field in later)), len(template))
    return (*template[:at], line, *template[at:])
