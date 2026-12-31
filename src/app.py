#!/usr/bin/env python3
"""Application entry point for arch-gtk."""
import sys


def _print_help() -> None:
    from constants import APP_NAME, APP_VER

    print(
        f"{APP_NAME} {APP_VER}\n"
        "Usage: arch-gtk [OPTION]\n\n"
        "Options:\n"
        "  --minimized    Start hidden in the system tray when tray mode is enabled\n"
        "  -V, --version  Show application version and exit\n"
        "  -h, --help     Show this help message and exit"
    )


def main() -> int:
    args = sys.argv[1:]
    if any(a in ("-h", "--help") for a in args):
        _print_help()
        return 0
    if any(a in ("-V", "--version") for a in args):
        from constants import APP_NAME, APP_VER

        print(f"{APP_NAME} {APP_VER}")
        return 0

    import init_gi  # noqa: F401
    from main import ArchGtkApp

    start_minimized = "--minimized" in args
    argv = [sys.argv[0]] + [a for a in args if a != "--minimized"]
    app = ArchGtkApp(start_minimized=start_minimized)
    return app.run(argv)


if __name__ == "__main__":
    sys.exit(main())
