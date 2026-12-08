from pathlib import Path

from PySide6.QtWidgets import QApplication

from app.ui.sources import SourcesPanel
from app.workspace.groups import SourceGroup


def groups(n: int) -> list[SourceGroup]:
    return [SourceGroup(Path(f"/in/Folder {i}"), (Path(f"/in/Folder {i}"),), False, 10) for i in range(n)]


def test_source_list_grows_with_its_folders_and_scrolls_only_when_the_room_runs_out(qapp):
    panel = SourcesPanel()
    panel.resize(260, 720)
    panel.show()
    bar = panel._list.verticalScrollBar()
    heights = []
    for n in (1, 4, 30, 2):
        panel.show_sources(groups(n), Path("/in/out"))
        QApplication.processEvents()
        heights.append(panel._list.height())
        assert (bar.maximum() > 0) == (n == 30)
    assert heights[0] < heights[1] < heights[2] and heights[3] < heights[1]
    assert panel.change_out.geometry().bottom() < panel.height()
    panel.close()
