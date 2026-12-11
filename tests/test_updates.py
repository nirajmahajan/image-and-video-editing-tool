import sys
from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QToolButton

from app import updates


class FakeManager:
    """Stands in for velopack.UpdateManager; `made` keeps the source each one was given."""

    made: list = []
    pending: str | None = None
    newest: str | None = None
    fails: bool = False

    def __init__(self, source) -> None:
        self.made.append(source)

    def get_current_version(self) -> str:
        return "0.1.0"

    def get_update_pending_restart(self):
        return SimpleNamespace(Version=self.pending) if self.pending else None

    def check_for_updates(self):
        if self.fails:
            raise RuntimeError("no network")
        return SimpleNamespace(TargetFullRelease=SimpleNamespace(Version=self.newest)) if self.newest else None

    def download_updates(self, info) -> None:
        FakeManager.downloads.append(info.TargetFullRelease.Version)


class FakeApp:
    """Stands in for velopack.App; `started` gets whether each start could apply an update."""

    def __init__(self, started: list[bool]) -> None:
        self.started = started
        self.applies = True

    def set_auto_apply_on_startup(self, apply: bool) -> "FakeApp":
        self.applies = apply
        return self

    def run(self) -> None:
        self.started.append(self.applies)


@pytest.fixture
def velopack(monkeypatch):
    FakeManager.made, FakeManager.downloads = [], []
    FakeManager.pending = FakeManager.newest = None
    FakeManager.fails = False
    started = []
    fake = SimpleNamespace(UpdateManager=FakeManager, GithubSource=lambda url: ("github", url),
                           App=lambda: FakeApp(started))
    monkeypatch.setitem(sys.modules, "velopack", fake)
    monkeypatch.delenv(updates.SOURCE_ENV, raising=False)
    fake.started = started
    return fake


@pytest.fixture
def packaged(monkeypatch):
    monkeypatch.setattr(sys, "frozen", True, raising=False)


def test_run_from_source_it_never_touches_velopack(velopack):
    FakeManager.newest = "9.0.0"
    updates.handle_install_events()
    assert updates.download_update() is None and updates.installed_version() is None
    assert velopack.started == [] and FakeManager.made == []


def test_packaged_it_downloads_the_newest_version_from_github(velopack, packaged):
    updates.handle_install_events()
    FakeManager.newest = "0.2.0"
    assert updates.download_update() == "0.2.0"
    assert velopack.started == [True] and FakeManager.downloads == ["0.2.0"]
    assert FakeManager.made == [("github", updates.RELEASES)] and updates.installed_version() == "0.1.0"


def test_an_update_already_downloaded_is_not_fetched_again(velopack, packaged):
    FakeManager.pending, FakeManager.newest = "0.2.0", "0.2.0"
    assert updates.download_update() == "0.2.0" and FakeManager.downloads == []


def test_up_to_date_or_offline_gives_nothing(velopack, packaged, caplog):
    assert updates.download_update() is None
    FakeManager.fails = True
    assert updates.download_update() is None
    assert "no network" in caplog.text


def test_a_second_start_installs_nothing_under_the_open_window(velopack, packaged):
    updates.handle_install_events(apply_update=False)
    assert velopack.started == [False]


def test_a_folder_of_releases_can_stand_in_for_github(velopack, packaged, monkeypatch, tmp_path):
    monkeypatch.setenv(updates.SOURCE_ENV, str(tmp_path))
    FakeManager.newest = "0.3.0"
    assert updates.download_update() == "0.3.0" and FakeManager.made == [str(tmp_path)]


def test_the_banner_says_which_version_opens_next_time(window):
    assert window.update_bar.isHidden()
    window.show_update_ready("0.2.0")
    assert not window.update_bar.isHidden()
    assert window.update_text.text() == "Version 0.2.0 is ready. It opens the next time you start the app."
    window.update_bar.findChild(QToolButton).click()
    assert window.update_bar.isHidden()
