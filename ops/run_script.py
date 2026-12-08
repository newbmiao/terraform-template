#!/usr/bin/env python3
"""Run a Python script with clean Ctrl+C (exit 130, no traceback).

"""
from __future__ import annotations

from pathlib import Path
import runpy
import sys
from collections.abc import Callable


def _exit_interrupt() -> None:
    print(file=sys.stderr)
    raise SystemExit(130)


def run_main(main_fn: Callable[[], int | None]) -> None:
    try:
        code = main_fn()
        raise SystemExit(code if code is not None else 0)
    except KeyboardInterrupt:
        _exit_interrupt()


def run_path(path: str) -> None:
    try:
        runpy.run_path(path, run_name="__main__")
    except KeyboardInterrupt:
        _exit_interrupt()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("usage: run_script.py <script.py> [args…]", file=sys.stderr)
        raise SystemExit(2)
    target = sys.argv[1]
    sys.argv = [target, *sys.argv[2:]]
    sys.path[0] = str(Path(target).resolve().parent)
    run_path(target)
