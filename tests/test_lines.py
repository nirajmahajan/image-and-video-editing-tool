from app.core.settings import Settings
from app.workspace.lines import SEPARATORS, Line, Part, parse_line, template_lines, template_of


def test_default_template_round_trips():
    template = Settings().template
    assert template_of(template_lines(template)) == template


def test_separator_and_own_text_are_kept():
    line = parse_line("{place} | {date} | Diwali")
    assert line.separator == " | "
    assert line.parts == [Part("field", "place"), Part("field", "date"), Part("text", "Diwali")]
    assert line.text() == "{place} | {date} | Diwali" and line.label == "Place | Date | Diwali"


def test_typed_braces_never_become_fields():
    line = Line([Part("text", "Goa {place} trip {"), Part("field", "date")])
    assert line.text() == "Goa trip · {date}"


def test_lines_the_editor_writes_come_back_unchanged():
    for parts in ([Part("text", "Diwali"), Part("field", "place")], [Part("field", "place"), Part("text", "a, b")],
                  [Part("field", "owner"), Part("text", "Pune | Goa"), Part("field", "date")]):
        for separator, _ in SEPARATORS:
            line = Line(list(parts), separator)
            back = parse_line(line.text())
            assert back.text() == line.text(), (parts, separator)
            if not any(separator in p.value for p in parts):  # text holding the separator may come back split
                assert back == line, (parts, separator)


def test_hand_written_lines_keep_their_meaning():
    assert parse_line("{place} / {date}").text() == "{place} / {date}"
    assert [p.value for p in parse_line("Photo by {owner}").parts] == ["Photo by", "owner"]


def test_empty_parts_and_lines_are_left_out():
    lines = [Line([Part("text", "  "), Part("field", "owner")]), Line()]
    assert template_of(lines) == ("{owner}",)
