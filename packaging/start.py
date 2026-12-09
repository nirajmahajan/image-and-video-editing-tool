"""The packaged app's entry. Worker processes stop at freeze_support, and Velopack's install steps run before the
window's imports, which an installer gives only seconds."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from app.updates import handle_install_events

    handle_install_events()
    from app.ui.app import main

    sys.exit(main())
