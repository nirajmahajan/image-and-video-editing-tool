"""Installing and updating the packaged app through Velopack; the app run from source does neither."""

from __future__ import annotations

import logging
import os
import sys
from typing import Any

RELEASES = "https://github.com/nirajmahajan/image-and-video-editing-tool"
SOURCE_ENV = "IVET_UPDATE_SOURCE"  # a folder or URL of releases to use instead of GitHub's (tests)

log = logging.getLogger(__name__)


def packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def handle_install_events(apply_update: bool = True) -> None:
    """Velopack's install, update and uninstall steps, and applying a downloaded update; either may restart the app.
    Applying one closes every window of the app."""
    if packaged():
        import velopack

        velopack.App().set_auto_apply_on_startup(apply_update).run()


def _manager() -> Any:
    import velopack

    return velopack.UpdateManager(os.environ.get(SOURCE_ENV) or velopack.GithubSource(RELEASES))


def installed_version() -> str | None:
    """The version Velopack installed; None from source, or from a build no installer put in place."""
    if not packaged():
        return None
    try:
        return _manager().get_current_version()
    except Exception as e:  # Velopack refuses an app it did not install
        log.info("Not installed by Velopack: %s", e)
        return None


def download_update() -> str | None:
    """Downloads the newest version for the next start and gives it; None when up to date or the check fails."""
    if not packaged():
        return None
    try:
        manager = _manager()
        if (pending := manager.get_update_pending_restart()) is not None:
            return pending.Version
        if (update := manager.check_for_updates()) is None:
            return None
        manager.download_updates(update)
        return update.TargetFullRelease.Version
    except Exception as e:  # offline, GitHub unreachable, or not installed by Velopack: the next start tries again
        log.warning("No update: %s", e)
        return None
