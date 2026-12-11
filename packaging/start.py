"""The packaged app's entry. Worker processes stop at freeze_support, and Velopack's install steps run before the
window's imports, which an installer gives only seconds."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from app.updates import handle_install_events

    open_window = None
    if any(a.startswith("--") for a in sys.argv[1:]):  # an install step or a self-test
        handle_install_events()
    else:
        from PySide6.QtWidgets import QApplication

        from app.single import OpenWindow, Other, hand_over

        other = hand_over(sys.argv[1:])
        if other is Other.SHOWN:
            sys.exit(0)
        handle_install_events(apply_update=other is Other.NONE)
        qt = QApplication(sys.argv)
        open_window = OpenWindow()  # before the window's imports: until then another start would open its own window
    from app.ui.app import main

    sys.exit(main(open_window))
