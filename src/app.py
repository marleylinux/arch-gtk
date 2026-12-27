#!/usr/bin/env python3
"""Application entry point for arch-gtk."""
import sys

import init_gi  # noqa: F401
from main import ArchGtkApp

if __name__ == "__main__":
    start_minimized = "--minimized" in sys.argv[1:]
    argv = [sys.argv[0]] + [a for a in sys.argv[1:] if a != "--minimized"]
    app = ArchGtkApp(start_minimized=start_minimized)
    sys.exit(app.run(argv))
