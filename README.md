# Face Scene Cut

Desktop tool that scans a video for **visible faces** (cvzone / MediaPipe), builds **time ranges** where a face is present, and exports **EDL + CSV** for DaVinci Resolve. Optional **one-click path**: send the same cuts to **Resolve Studio** over the scripting API and **queue a Deliver render**.

## What it does

- **Detect**: Sample frames (configurable stride), merge face-visible ranges with a **gap buffer** (seconds without a face before a segment ends).
- **Export**: Writes `<basename>_faces.edl` and `<basename>_faces.csv` next to the video or into a folder you choose.
- **Resolve** (Studio, external scripting = Local): Imports the clip, creates an `AutoFace_<timestamp>` timeline with **trimmed subclips** per segment, optionally starts **Deliver** with a named preset.

## Requirements

- Windows 10/11, **Python 3.10+** (64-bit recommended).
- For **DaVinci**: **Resolve Studio**, *Preferences → System → General → External scripting using = Local*, same privilege level as Python (both normal or both admin).
- **MediaPipe / cvzone:** Face detection uses **cvzone**, which still needs **`mediapipe.solutions`**. Google’s **0.10.30+** PyPI wheels removed that legacy API. Pin: **`mediapipe>=0.10.9,<0.10.30`** (e.g. **0.10.21**). If you see `no attribute 'solutions'` on 0.10.30, run: `python -m pip install "mediapipe>=0.10.9,<0.10.30"`.
- **After installing mediapipe 0.10.21 in a “full” Python:** that build pulls **NumPy 1.x** and **protobuf 4.x**. That **conflicts** with other packages in the *same* environment, e.g. **TensorFlow 2.20** (expects **protobuf ≥ 5.28**) or **opencv-python-headless 4.13** (expects **NumPy ≥ 2**). Pip is correct to warn — those requirements **cannot all be true at once**. **Use a dedicated virtualenv for Face Scene Cut** (`install_venv.bat` / `.venv`) with **only** `requirements.txt`, and keep TensorFlow / other ML stacks in **another** interpreter or venv. Do **not** try to “fix” the warnings by force-upgrading NumPy/protobuf inside that same global install if you still need legacy mediapipe for this app.

## Install

Uses the **`python` on your PATH** (no virtual environment unless you opt in).

1. Clone or copy this folder.
2. Double-click **`install.bat`**. It prints which Python runs, runs **`check_dependencies.py`**, and only runs **`pip install -r requirements.txt`** if something is missing.
3. Start the app — double-click **`start_gui.bat`**, or from a terminal:

```bat
python app.py
```

**`start_gui.bat`** changes to this folder, uses **`.venv`** if it exists (after `install_venv.bat`), otherwise the **`python` on your PATH**. If the GUI exits with an error, the window stays open so you can read the message.

Optional isolated environment: **`install_venv.bat`** creates `.venv` and installs there.

## GUI

- **Drag-and-drop** a video onto the window (`tkinterdnd2`; if it fails, use **Browse**).
- **Detection**: gap buffer (seconds), frame stride, minimum detection confidence.
- **Console**: expandable log with progress lines during analysis.
- **Settings** (gear): opens **beside the main window** (position is remembered). Same **dark/light** styling; **language** EN/DE; **Deliver render preset**; optional **custom DaVinci paths** — saved in `videocut_config.json` (see `videocut_config.example.json`). Main window size/position is also restored on startup.
- **Troubleshooting:** An older build used **`CTkScrollableFrame` + `<Map>`** in Settings and could hit **`RecursionError`** (CustomTkinter scrollbar). The dialog now uses a plain **`CTkFrame`** body; see **`design_kit/README.md`** and **`Davinci API start/README.md`** if you fork the pattern.
- **File drag-and-drop:** The main window subclasses **`TkinterDnD.DnDWrapper`** and sets **`self.TkdndVersion = TkinterDnD._require(self)`** (calling `_require` on plain `ctk.CTk` is not enough). Drops are accepted on the root window and on the video card / path widgets.
- **Send to DaVinci Resolve**: runs in a background thread with proper COM init for the Resolve API.

## One-file EXE build

1. Run **`install.bat`**.
2. Run **`onefile.bat`** — uses **`Videocut.spec`** (PyInstaller one-file). Output: `dist/FaceSceneCut.exe`.

If the built EXE crashes on import (missing MediaPipe / OpenCV / Tcl pieces), extend **`Videocut.spec`**: add `hiddenimports`, or extra `collect_all(...)` / `collect_dynamic_libs("cv2")` entries — do not rely only on one-off CLI flags so builds stay reproducible.

## Files

| File | Role |
|------|------|
| `start_gui.bat` | Launch `app.py` (`.venv` if present, else PATH Python) |
| `app.py` | CustomTkinter UI, threading, optional DnD |
| `face_analysis.py` | Face segment detection |
| `export_edl.py` | EDL + CSV writers |
| `davinci_api.py` | Resolve connection helpers (copied from the bundled “DaVinci API start” kit) |
| `resolve_pipeline.py` | Import clip, timeline trims, optional render |
| `theme_palette.py` | Dark/light palette (from design kit) |
| `i18n.py` | UI strings |

## License

This project is licensed under [MIT + NO CLAUDE (MITNC-1.0)](LICENSE).
