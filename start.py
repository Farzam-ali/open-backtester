#!/usr/bin/env python3
"""Start Open Backtester and open it in your browser.

    python start.py                    (Windows: py start.py  - or double-click start.bat / start.command on macOS)
    python start.py --port 8778        another port
    python start.py --no-browser       don't open the browser
"""
import os
import sys

if sys.version_info < (3, 9):
    sys.exit("Open Backtester needs Python 3.9 or newer (this is %s). Get it from https://www.python.org/downloads/"
             % sys.version.split()[0])

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from backtester.server import main  # noqa: E402

if __name__ == "__main__":
    main()
