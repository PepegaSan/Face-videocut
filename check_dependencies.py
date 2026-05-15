#!/usr/bin/env python3
"""Exit 0 if runtime deps are importable; else print missing pip names and exit 1."""

from __future__ import annotations

import importlib
import importlib.util
import sys

# (import_name, pip_distribution_hint for error message)
REQUIRED = [
    ("customtkinter", "customtkinter"),
    ("cv2", "opencv-python"),
    ("cvzone", "cvzone"),
    ("mediapipe", "mediapipe"),
    ("numpy", "numpy"),
    ("tkinterdnd2", "tkinterdnd2"),
]


def main() -> int:
    exe = sys.executable
    ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    print(f"Python: {exe}")
    print(f"Version: {ver}")
    if sys.version_info < (3, 10):
        print("Need Python 3.10 or newer.")
        return 1

    missing: list[str] = []
    for mod, hint in REQUIRED:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(hint)

    if missing:
        print("Missing or broken imports for:", ", ".join(missing))
        print(f'Install with:  python -m pip install -r requirements.txt')
        return 1

    # cvzone uses mediapipe.solutions — removed from mediapipe 0.10.30+ (PyPI rewrite).
    try:
        mp = importlib.import_module("mediapipe")
        try:
            _ = mp.solutions  # type: ignore[attr-defined]
        except Exception:
            print(
                "mediapipe is installed but 'solutions' is missing (too new for cvzone).\n"
                "The legacy Solutions API was removed starting with mediapipe 0.10.30.\n"
                f"Your file: {getattr(mp, '__file__', '?')}\n"
                'Fix:  python -m pip install "mediapipe>=0.10.9,<0.10.30"'
            )
            return 1
    except ImportError:
        pass

    print("All required packages are importable.")
    if importlib.util.find_spec("tensorflow") is not None:
        print(
            "\nNote: tensorflow is also importable in this environment. "
            "It usually wants newer NumPy/protobuf than legacy mediapipe (0.10.x). "
            "If you hit odd import errors, use a separate venv for Face Scene Cut only."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
