#!/usr/bin/env python3
"""Application entry point for arch-gtk."""
import sys

import init_gi  # noqa: F401
from main import ArchGtkApp

if __name__ == "__main__":
    app = ArchGtkApp()
    sys.exit(app.run(sys.argv))
