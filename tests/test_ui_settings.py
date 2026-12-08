import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QToolButton
from PySide6.QtTest import QTest

from app.core.places import PlaceSource
from app.core.settings import Mode
from app.core.thumbs import ThumbCache
from app.ui.dialogs import EditLinesDialog
from app.ui.settings_panel import AUTO, TYPE
from app.ui.window import MainWindow
from app.ui.workers import BatchWorker, PreviewWorker, SessionWorker, ThumbLoader
from app.workspace.lines import Part
from app.workspace.prefs import PRESETS, load_prefs
from app.workspace.session import Session
from tests.conftest import settled, wait_until
from tests.test_plan import tree
from tests.test_ui_views import after, answers, info, place


@pytest.fixture
def loaded(window, tmp_path, fixtures_dir):
    root = tree(tmp_path, fixtures_dir, {
        "trip/pune.jpg": "metadata/gps_city.jpg", "trip/sea.jpg": "metadata/gps_ocean.jpg",
        "home/plain.png": "formats/small.png"})
    window.add_inputs([root])
    wait_until(lambda: settled(window))
    return window


def choose(box, data) -> None:
    i = box.findData(data)
    box.setCurrentIndex(i)
    box.activated.emit(i)


def preview_key(panel) -> int:
    return panel.picture.pixmap().cacheKey()


def test_frame_tile_changes_setting_and_preview(loaded):
    panel = loaded.settings
    wait_until(lambda: not panel.picture.pixmap().isNull())
    before = preview_key(panel)
    after(loaded, lambda: QTest.mouseClick(panel.tiles["band"], Qt.MouseButton.LeftButton))
    assert loaded.snap.settings.frame.kind == "band"
    assert panel.tiles["band"].checked and not panel.tiles["classic"].checked
    wait_until(lambda: preview_key(panel) != before)


def test_preset_switch_and_changed_label(loaded):
    panel, names = loaded.settings, list(PRESETS)
    assert loaded.preset.currentText() == "Google Photos"
    after(loaded, lambda: QTest.mouseClick(panel.tiles["band"], Qt.MouseButton.LeftButton))
    assert loaded.preset.currentText() == "Google Photos (changed)"
    i = names.index("Print")
    loaded.preset.setCurrentIndex(i)
    after(loaded, lambda: loaded.preset.activated.emit(i))
    assert loaded.preset.currentText() == "Print"
    assert loaded.preset.itemText(names.index("Google Photos")) == "Google Photos"
    assert panel.tiles["mat"].checked and panel.quality.currentText() == "Unchanged"


def test_owner_saved_app_wide(loaded, tmp_path):
    panel = loaded.settings
    panel.owner.setText("  ©  Mahajan family ")
    after(loaded, panel.owner.editingFinished.emit)
    assert loaded.snap.owner == "© Mahajan family"
    assert "© Mahajan family" in info(loaded, "pune.jpg").stamp_lines
    loaded.close()
    assert load_prefs(tmp_path / "app").owner == "© Mahajan family"


def test_auto_note_lists_the_places_auto_gives(loaded):
    note = loaded.settings.auto_note.text()
    pune = info(loaded, "pune.jpg").place.text
    assert pune in note and "1 photo" in note
    assert "No place" in note and f"{loaded.snap.without_place} photos" in note


def test_session_place_combo(loaded):
    panel = loaded.settings
    asked = answers(panel, "place_answer", ("set", "Goa"))
    after(loaded, lambda: choose(panel.place, TYPE))
    assert asked == [()]
    assert loaded.snap.session_place == "Goa" and panel.place.currentText() == "Goa"
    assert place(loaded, "pune.jpg") == ("Goa", PlaceSource.SESSION)
    assert "“Goa”" in panel.auto_note.text()
    after(loaded, lambda: choose(panel.place, AUTO))
    assert loaded.snap.session_place is None and place(loaded, "pune.jpg")[1] is PlaceSource.AUTO


def test_cancelled_typed_place_changes_nothing(loaded):
    panel = loaded.settings
    answers(panel, "place_answer", None)
    choose(panel.place, TYPE)
    assert panel.place.currentData() == AUTO and loaded.snap.session_place is None


def test_edit_lines_builds_template(loaded):
    panel = loaded.settings
    template = ("{owner}", "{place} · {date}", "{camera}")
    asked = answers(panel, "lines_answer", template)
    after(loaded, panel.edit_lines.click)
    assert asked == [(PRESETS["Google Photos"]["template"],)]
    assert loaded.snap.settings.template == template
    assert chip_texts(panel) == ["Owner", "Place · Date", "Camera"]


def chip_texts(panel) -> list[str]:
    widgets = [panel.chips.itemAt(i).widget() for i in range(panel.chips.count())]
    return [w.text() if isinstance(w, QToolButton | QLabel) else w.findChild(QLabel).text() for w in widgets]


def test_stamp_lines_left_off_and_put_back(loaded):
    panel = loaded.settings
    assert chip_texts(panel) == ["Owner", "Place", "Date"]
    place_text = info(loaded, "pune.jpg").place.text
    assert place_text in info(loaded, "pune.jpg").stamp_lines
    after(loaded, panel.chips.itemAt(1).widget().findChild(QToolButton).click)
    assert loaded.snap.settings.template == ("{owner}", "{date}")
    assert chip_texts(panel) == ["Owner", "Date", "Add"]
    assert place_text not in info(loaded, "pune.jpg").stamp_lines
    for _ in range(2):
        after(loaded, panel.chips.itemAt(0).widget().findChild(QToolButton).click)
    assert loaded.snap.settings.template == () and info(loaded, "pune.jpg").stamp_lines == ()
    assert chip_texts(panel) == ["No stamp text", "Add"]
    add = panel.chips.itemAt(1).widget()
    assert [a.text() for a in add.menu().actions()] == ["Owner", "Place", "Date"]
    after(loaded, add.menu().actions()[1].trigger)
    assert loaded.snap.settings.template == ("{place}",)


def test_just_compress_preset_leaves_photos_unmarked(loaded):
    i = list(PRESETS).index("Just compress")
    loaded.preset.setCurrentIndex(i)
    after(loaded, lambda: loaded.preset.activated.emit(i))
    s = loaded.snap.settings
    assert (s.mode, s.frame.kind, s.template) == (Mode.AUTO, "none", ())
    assert loaded.settings.tiles["none"].checked and chip_texts(loaded.settings) == ["No stamp text", "Add"]


def test_more_settings_collapsed_by_default(loaded):
    panel = loaded.settings
    assert panel.more.isHidden()
    panel.more_button.click()
    assert not panel.more.isHidden()


def test_settings_restored_after_restart(loaded, et, tmp_path):
    panel = loaded.settings
    after(loaded, lambda: QTest.mouseClick(panel.tiles["mat"], Qt.MouseButton.LeftButton))
    after(loaded, lambda: (panel.quality.setCurrentIndex(2), panel.quality.activated.emit(2)))
    loaded.close()
    app_dir = tmp_path / "app"
    worker = SessionWorker(lambda: Session(et, app_dir, load_prefs(app_dir)))
    thumbs, previews = ThumbLoader(ThumbCache(tmp_path / "thumbs")), PreviewWorker()
    again = MainWindow(worker, thumbs, previews, BatchWorker())
    try:
        wait_until(lambda: again.snap is not None)
        assert again.snap.settings.frame.kind == "mat" and again.snap.settings.mode is Mode.MANUAL
        assert again.settings.tiles["mat"].checked and again.settings.quality.currentText() == "Manual"
        assert not again.settings.manual_row.isHidden()
        assert again.preset.currentText() == "Google Photos (changed)"
    finally:
        worker.close()
        thumbs.stop()
        previews.stop()


def test_edit_lines_dialog_builds_the_template(qapp):
    d = EditLinesDialog(None, ("{owner}", "{place} · {date}"))
    d.add_line()
    d.add_part(2, Part("field", "camera"))
    d.add_part(2, Part("text", ""))
    d.set_text(2, 1, "shot on {phone}")
    d.set_separator(1, " | ")
    d.move_line(2, -1)
    d.remove_part(0, 0)
    assert d.value() == ("{camera} · shot on", "{place} | {date}")
    assert d.rows.count() == 3
    d.remove_line(0)
    d.remove_line(0)
    d.remove_line(0)
    assert d.value() == ()
