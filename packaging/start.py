"""The packaged app's entry. Worker processes stop at freeze_support, before the window's imports."""

import multiprocessing
import sys

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from app.ui.app import main

    sys.exit(main())
