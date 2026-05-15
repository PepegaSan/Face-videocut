#!/usr/bin/env python3
"""Face Scene Cut — GUI: drag-drop video, face segments, EDL/CSV, optional DaVinci Resolve."""

from __future__ import annotations

import os

# Before any stack that might load native ML code in child workflows, hint loggers
# (full suppression of C++ stderr to the Windows console is handled in face_analysis).
os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
os.environ.setdefault("GLOG_minloglevel", "2")
os.environ.setdefault("GRPC_VERBOSITY", "ERROR")
os.environ.setdefault("ABSL_MIN_LOGLEVEL", "2")

import json
import queue
import re
import threading
import traceback
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import tkinter

import customtkinter as ctk
from tkinter import filedialog, messagebox
from tkinterdnd2 import DND_FILES, TkinterDnD

_ROOT = Path(__file__).resolve().parent
import sys

if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from detection_presets import PRESET_ORDER, PRESETS, normalize_preset_id  # noqa: E402
from export_edl import write_face_segments_edl, write_segments_csv  # noqa: E402
from face_analysis import analyze_face_segments  # noqa: E402
from i18n import tr  # noqa: E402
from theme_palette import PALETTE_DARK, PALETTE_LIGHT  # noqa: E402

CONFIG_PATH = _ROOT / "videocut_config.json"
_GEOM_RE = re.compile(r"^(\d+)x(\d+)\+(-?\d+)\+(-?\d+)$")

BTN_RADIUS = 10
BTN_H = 36
FONT_APP_TITLE = ("Segoe UI Black", 18)
FONT_UI = ("Segoe UI", 14)
FONT_UI_SM = ("Segoe UI", 12)
FONT_HINT = ("Segoe UI", 11)
FONT_SECTION = ("Segoe UI Semibold", 15)
FONT_BTN = ("Segoe UI Black", 10)
FONT_BTN_PRIMARY = ("Segoe UI Black", 11)


def _load_config() -> dict:
    if CONFIG_PATH.is_file():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                return json.load(f)
        except (OSError, json.JSONDecodeError):
            pass
    return {
        "lang": "en",
        "buffer_sec": 0.5,
        "frame_stride": 5,
        "min_detection_con": 0.5,
        "detect_max_width": 0,
        "include_body_without_face": False,
        "body_after_no_face_sec": None,
        "render_preset": "YouTube - 1080p",
        "output_dir": "",
        "console_expanded": True,
        "resolve_exe": "",
        "resolve_scripting_modules": "",
        "resolve_fusionscript_dll": "",
        "detection_preset": "balanced",
        "model_selection": 1,
        "main_window_geometry": "",
        "settings_window_geometry": "",
    }


def _save_config(cfg: dict) -> None:
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except OSError:
        pass


class FaceCutApp(ctk.CTk, TkinterDnD.DnDWrapper):
    """CTk + ``TkinterDnD.DnDWrapper`` so file drops work (``_require`` alone on CTk is not enough)."""

    def __init__(self) -> None:
        ctk.set_default_color_theme("blue")
        ctk.set_appearance_mode("dark")
        super().__init__(fg_color=PALETTE_DARK["bg"])
        try:
            self.TkdndVersion = TkinterDnD._require(self)
        except Exception:
            self.TkdndVersion = None

        self._cfg = _load_config()
        self._lang = str(self._cfg.get("lang") or "en")
        self._pal: dict[str, str] = dict(PALETTE_DARK)
        self._appearance = ctk.StringVar(value="dark")

        self._video_path = ""
        self._segments: List[Tuple[float, float]] = []
        self._analysis_meta: dict[str, Any] = {}
        self._busy = False
        self._log_q: queue.Queue[str] = queue.Queue()
        self._console_expanded = bool(self._cfg.get("console_expanded", True))

        self._buf = ctk.StringVar(value=str(self._cfg.get("buffer_sec", 0.5)))
        self._stride = ctk.StringVar(value=str(self._cfg.get("frame_stride", 5)))
        self._minconf = ctk.StringVar(value=str(self._cfg.get("min_detection_con", 0.5)))
        self._detect_max_width = ctk.StringVar(value=str(int(self._cfg.get("detect_max_width", 0) or 0)))
        self._include_body = ctk.BooleanVar(value=bool(self._cfg.get("include_body_without_face", False)))
        _bg_cfg = self._cfg.get("body_after_no_face_sec")
        if _bg_cfg is not None and str(_bg_cfg).strip() != "":
            try:
                self._body_after_no_face = ctk.StringVar(value=f"{float(_bg_cfg):g}")
            except (TypeError, ValueError):
                self._body_after_no_face = ctk.StringVar(value="")
        else:
            self._body_after_no_face = ctk.StringVar(value="")
        self._detection_preset_id = normalize_preset_id(str(self._cfg.get("detection_preset", "balanced")))
        self._model_sel = int(
            self._cfg.get(
                "model_selection",
                PRESETS[self._detection_preset_id]["model_selection"],
            )
        )
        self._detect_preset_display = ctk.StringVar(
            value=tr(self._lang, f"preset_menu_{self._detection_preset_id}")
        )
        self._outdir = ctk.StringVar(value=str(self._cfg.get("output_dir") or ""))
        self._preset = ctk.StringVar(value=str(self._cfg.get("render_preset") or "YouTube - 1080p"))
        self._render_after = ctk.BooleanVar(value=False)
        self._resolve_exe = ctk.StringVar(value=str(self._cfg.get("resolve_exe") or ""))
        self._resolve_modules = ctk.StringVar(value=str(self._cfg.get("resolve_scripting_modules") or ""))
        self._resolve_dll = ctk.StringVar(value=str(self._cfg.get("resolve_fusionscript_dll") or ""))

        self.title(tr(self._lang, "app_title"))
        self.minsize(760, 640)
        self._geometry_save_after_id: Optional[str] = None
        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        self._build()
        self._apply_palette()
        self._install_dnd()
        self._apply_resolve_path_overrides()
        self._restore_main_window_geometry()
        self.bind("<Configure>", self._on_main_configure_maybe_save_geom, add="+")
        self._poll_log_queue()
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ------------------------------------------------------------------ DnD
    def _install_dnd(self) -> None:
        self._dnd_ok = False
        if getattr(self, "TkdndVersion", None) is None:
            return
        targets: list[Any] = [self]
        for name in ("_card_drop", "_lbl_drop", "_ent_path"):
            w = getattr(self, name, None)
            if w is not None:
                targets.append(w)
        for w in targets:
            try:
                w.drop_target_register(DND_FILES)
                w.dnd_bind("<<Drop>>", self._on_drop_files)
                self._dnd_ok = True
            except (tkinter.TclError, AttributeError):
                continue
        if hasattr(self, "_lbl_dnd"):
            if self._dnd_ok:
                self._lbl_dnd.configure(
                    text="tkinterdnd2 — drop video on window or on the video area above"
                )
            else:
                self._lbl_dnd.configure(text="tkinterdnd2 inactive — use Browse")

    def _paths_from_drop_data(self, raw: str) -> List[str]:
        """Parse tkdnd / Windows ``{C:\\path}\\ {C:\\b}`` into a list of paths."""
        raw = (raw or "").strip()
        if not raw:
            return []
        out: List[str] = []
        depth = 0
        cur: list[str] = []
        for ch in raw:
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0 and cur:
                    p = "".join(cur).strip()
                    if p:
                        out.append(p)
                    cur = []
            else:
                if depth > 0:
                    cur.append(ch)
        if out:
            return out
        try:
            return [str(x) for x in self.tk.splitlist(raw)]
        except tkinter.TclError:
            return [raw.strip().strip("{}")]

    def _on_drop_files(self, event: Any) -> None:
        raw = (getattr(event, "data", None) or "").strip()
        paths = self._paths_from_drop_data(raw)
        if not paths:
            return
        video_ext = (".mp4", ".mov", ".mkv", ".avi", ".webm", ".m4v")
        for path in paths:
            p = str(path).strip().strip('"')
            if p.lower().startswith("file:"):
                p = p[5:].lstrip("/")
                if len(p) > 2 and p[0] == "/" and p[2] == ":":
                    p = p[1:]
            low = p.lower()
            if low.endswith(video_ext):
                self._set_video(p)
                return

    # ----------------------------------------------------------------- build
    def _build(self) -> None:
        p = self._pal

        self._frame_top = ctk.CTkFrame(self, corner_radius=0, height=56)
        self._frame_top.grid(row=0, column=0, sticky="ew")
        self._frame_top.grid_columnconfigure(1, weight=1)

        self._lbl_title = ctk.CTkLabel(
            self._frame_top,
            text=tr(self._lang, "app_title"),
            font=FONT_APP_TITLE,
            fg_color="transparent",
        )
        self._lbl_title.grid(row=0, column=0, padx=(18, 10), pady=12, sticky="w")

        self._lbl_status = ctk.CTkLabel(
            self._frame_top,
            text=tr(self._lang, "status_idle"),
            font=FONT_UI,
            fg_color="transparent",
        )
        self._lbl_status.grid(row=0, column=1, sticky="w", padx=6, pady=12)

        self._btn_settings = ctk.CTkButton(
            self._frame_top,
            text=tr(self._lang, "settings"),
            width=110,
            command=self._open_settings,
            **self._button_kw("ghost"),
        )
        self._btn_settings.grid(row=0, column=2, padx=(6, 8), pady=8, sticky="e")

        self._body = ctk.CTkFrame(self)
        self._body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(8, 6))
        self._body.grid_columnconfigure(0, weight=1)
        # Only the console row grows; action card stays natural height so preset/render fields are not clipped.
        self._body.grid_rowconfigure(2, weight=0)

        # --- Drop / path card
        self._card_drop = ctk.CTkFrame(
            self._body, corner_radius=10, border_width=1, fg_color=p["panel_elev"], border_color=p["border"]
        )
        self._card_drop.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        self._card_drop.grid_columnconfigure(0, weight=1)

        self._lbl_drop = ctk.CTkLabel(
            self._card_drop,
            text=tr(self._lang, "drop_hint"),
            font=FONT_UI,
            fg_color="transparent",
            anchor="w",
        )
        self._lbl_drop.grid(row=0, column=0, sticky="ew", padx=12, pady=(12, 4))

        self._ent_path = ctk.CTkEntry(self._card_drop, font=FONT_UI_SM, height=32)
        self._ent_path.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))
        self._ent_path.configure(state="readonly")

        self._btn_browse = ctk.CTkButton(
            self._card_drop,
            text=tr(self._lang, "browse"),
            width=120,
            command=self._browse_video,
            **self._button_kw("ghost"),
        )
        self._btn_browse.grid(row=1, column=1, padx=12, pady=(0, 8), sticky="e")

        # --- Params card
        self._card_params = ctk.CTkFrame(
            self._body, corner_radius=10, border_width=1, fg_color=p["panel_elev"], border_color=p["border"]
        )
        self._card_params.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._card_params.grid_columnconfigure(2, weight=1)

        self._lbl_params_title = ctk.CTkLabel(
            self._card_params,
            text=tr(self._lang, "card_params"),
            font=FONT_SECTION,
            fg_color="transparent",
            anchor="w",
        )
        self._lbl_params_title.grid(row=0, column=0, columnspan=3, sticky="w", padx=12, pady=(10, 6))

        self._lbl_detect_preset = ctk.CTkLabel(
            self._card_params,
            text=tr(self._lang, "lbl_detect_preset"),
            font=FONT_UI,
            fg_color="transparent",
            width=200,
            anchor="w",
        )
        self._lbl_detect_preset.grid(row=1, column=0, padx=(12, 8), pady=(2, 4), sticky="w")
        self._menu_detect_preset = ctk.CTkOptionMenu(
            self._card_params,
            values=[tr(self._lang, f"preset_menu_{pid}") for pid in PRESET_ORDER],
            variable=self._detect_preset_display,
            command=self._on_detect_preset_select,
            width=260,
            font=FONT_UI,
            dropdown_font=FONT_UI_SM,
        )
        self._menu_detect_preset.grid(row=1, column=1, sticky="w", padx=0, pady=(2, 4))
        self._hint_detect_preset = ctk.CTkLabel(
            self._card_params,
            text=tr(self._lang, "hint_detect_preset"),
            font=FONT_HINT,
            fg_color="transparent",
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self._hint_detect_preset.grid(row=1, column=2, sticky="ew", padx=(12, 12), pady=(2, 4))

        self._param_row(self._card_params, 2, "lbl_buffer", "hint_buffer", self._buf, "buf")
        self._param_row(self._card_params, 3, "lbl_stride", "hint_stride", self._stride, "stride")
        self._param_row(self._card_params, 4, "lbl_minconf", "hint_minconf", self._minconf, "conf")
        self._param_row(
            self._card_params, 5, "lbl_detect_max_width", "hint_detect_max_width", self._detect_max_width, "maxw"
        )
        self._chk_include_body = ctk.CTkCheckBox(
            self._card_params,
            text=tr(self._lang, "lbl_include_body"),
            variable=self._include_body,
            font=FONT_UI,
        )
        self._chk_include_body.grid(row=6, column=0, columnspan=2, padx=(12, 8), pady=(8, 4), sticky="w")
        self._hint_include_body = ctk.CTkLabel(
            self._card_params,
            text=tr(self._lang, "hint_include_body"),
            font=FONT_HINT,
            fg_color="transparent",
            anchor="w",
            justify="left",
            wraplength=560,
        )
        self._hint_include_body.grid(row=6, column=2, sticky="ew", padx=(12, 12), pady=(8, 4))
        self._param_row(
            self._card_params,
            7,
            "lbl_body_after_no_face",
            "hint_body_after_no_face",
            self._body_after_no_face,
            "bodygate",
        )

        # --- Actions + output
        self._card_act = ctk.CTkFrame(
            self._body, corner_radius=10, border_width=1, fg_color=p["panel_elev"], border_color=p["border"]
        )
        self._card_act.grid(row=2, column=0, sticky="new", pady=(0, 8))
        self._card_act.grid_columnconfigure(0, weight=1)

        self._lbl_act_title = ctk.CTkLabel(
            self._card_act,
            text=tr(self._lang, "card_actions"),
            font=FONT_SECTION,
            fg_color="transparent",
            anchor="w",
        )
        self._lbl_act_title.grid(row=0, column=0, columnspan=4, sticky="w", padx=12, pady=(10, 6))

        self._btn_analyze = ctk.CTkButton(
            self._card_act,
            text=tr(self._lang, "analyze"),
            width=160,
            command=self._start_analyze,
            **self._button_kw("primary_emphasis"),
        )
        self._btn_analyze.grid(row=1, column=0, padx=12, pady=4, sticky="w")

        self._btn_export = ctk.CTkButton(
            self._card_act,
            text=tr(self._lang, "export"),
            width=160,
            command=self._export_files,
            **self._button_kw("ghost"),
        )
        self._btn_export.grid(row=1, column=1, padx=6, pady=4, sticky="w")

        self._btn_resolve = ctk.CTkButton(
            self._card_act,
            text=tr(self._lang, "send_resolve"),
            width=200,
            command=self._start_resolve,
            **self._button_kw("ghost"),
        )
        self._btn_resolve.grid(row=1, column=2, padx=6, pady=4, sticky="w")

        self._sw_render = ctk.CTkSwitch(
            self._card_act,
            text=tr(self._lang, "render_after"),
            variable=self._render_after,
            onvalue=True,
            offvalue=False,
            font=FONT_UI_SM,
        )
        self._sw_render.grid(row=2, column=0, columnspan=2, padx=12, pady=(8, 4), sticky="w")

        self._lbl_out = ctk.CTkLabel(
            self._card_act,
            text=tr(self._lang, "lbl_outdir"),
            font=FONT_UI,
            fg_color="transparent",
            anchor="w",
        )
        self._lbl_out.grid(row=3, column=0, padx=12, pady=(6, 2), sticky="w")

        out_row = ctk.CTkFrame(self._card_act, fg_color="transparent")
        out_row.grid(row=4, column=0, columnspan=4, sticky="ew", padx=8, pady=(0, 6))
        out_row.grid_columnconfigure(0, weight=1)

        self._ent_outdir = ctk.CTkEntry(out_row, textvariable=self._outdir, font=FONT_UI_SM, height=32)
        self._ent_outdir.grid(row=0, column=0, sticky="ew", padx=4)

        self._btn_outbrowse = ctk.CTkButton(
            out_row,
            text=tr(self._lang, "browse_out"),
            width=100,
            command=self._browse_outdir,
            **self._button_kw("ghost"),
        )
        self._btn_outbrowse.grid(row=0, column=1, padx=4)

        self._lbl_preset = ctk.CTkLabel(
            self._card_act,
            text=tr(self._lang, "lbl_preset"),
            font=FONT_UI,
            fg_color="transparent",
            anchor="w",
        )
        self._lbl_preset.grid(row=5, column=0, padx=12, pady=(4, 2), sticky="nw")

        self._ent_preset = ctk.CTkEntry(self._card_act, textvariable=self._preset, font=FONT_UI_SM, height=32)
        self._ent_preset.grid(row=6, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 8))

        self._hint_preset = ctk.CTkLabel(
            self._card_act,
            text=tr(self._lang, "hint_preset"),
            font=FONT_HINT,
            fg_color="transparent",
            anchor="w",
            justify="left",
            wraplength=720,
        )
        self._hint_preset.grid(row=7, column=0, columnspan=4, sticky="ew", padx=12, pady=(0, 6))

        self._card_act_spacer = ctk.CTkFrame(self._card_act, fg_color="transparent", height=1)
        self._card_act_spacer.grid(row=8, column=0, columnspan=4, sticky="ew")

        # --- Console
        self._console_header = ctk.CTkFrame(self._body, fg_color="transparent")
        self._console_header.grid(row=3, column=0, sticky="ew", pady=(0, 4))
        self._btn_console = ctk.CTkButton(
            self._console_header,
            text=tr(self._lang, "console_toggle_hide" if self._console_expanded else "console_toggle_show"),
            width=120,
            command=self._toggle_console,
            **self._button_kw("ghost"),
        )
        self._btn_console.pack(side="left", padx=0)

        self._console_frame = ctk.CTkFrame(self._body, corner_radius=8, border_width=1)
        self._console_frame.grid(row=4, column=0, sticky="nsew", pady=(0, 6))
        # ~2× default console height at startup; grows further when the window is resized vertically.
        self._body.grid_rowconfigure(4, weight=1, minsize=360)
        self._console_frame.grid_columnconfigure(0, weight=1)
        self._console_frame.grid_rowconfigure(0, weight=1)

        self._txt_log = ctk.CTkTextbox(
            self._console_frame,
            font=("Consolas", 12),
            wrap="word",
            height=360,
            activate_scrollbars=True,
        )
        self._txt_log.grid(row=0, column=0, sticky="nsew", padx=4, pady=4)
        if not self._console_expanded:
            self._console_frame.grid_remove()

        # bottom bar
        self._bar = ctk.CTkFrame(self, corner_radius=0, height=44)
        self._bar.grid(row=2, column=0, sticky="ew")

        self._seg = ctk.CTkSegmentedButton(
            self._bar,
            values=["dark", "light"],
            variable=self._appearance,
            command=lambda _v: self._on_appearance(),
            font=FONT_UI_SM,
        )
        self._seg.pack(side="left", padx=12, pady=6)

        dnd_note = "tkinterdnd2 active" if getattr(self, "_dnd_ok", False) else "tkinterdnd2 unavailable — use Browse"
        self._lbl_dnd = ctk.CTkLabel(self._bar, text=dnd_note, font=FONT_HINT, fg_color="transparent")
        self._lbl_dnd.pack(side="left", padx=12)

    def _param_row(
        self,
        parent: ctk.CTkFrame,
        row: int,
        label_key: str,
        hint_key: str,
        var: ctk.StringVar,
        name: str,
    ) -> None:
        lbl = ctk.CTkLabel(
            parent,
            text=tr(self._lang, label_key),
            font=FONT_UI,
            fg_color="transparent",
            width=200,
            anchor="w",
        )
        lbl.grid(row=row, column=0, padx=(12, 8), pady=4, sticky="w")
        ent = ctk.CTkEntry(parent, textvariable=var, width=120, font=FONT_UI)
        ent.grid(row=row, column=1, sticky="w", padx=0, pady=4)
        tip = ctk.CTkLabel(
            parent,
            text=tr(self._lang, hint_key),
            font=FONT_HINT,
            fg_color="transparent",
            anchor="w",
            justify="left",
            wraplength=560,
        )
        tip.grid(row=row, column=2, sticky="ew", padx=(12, 12), pady=4)
        setattr(self, f"_pl_{name}_lbl", lbl)
        setattr(self, f"_pl_{name}_ent", ent)
        setattr(self, f"_pl_{name}_tip", tip)

    def _detect_preset_label(self, pid: str) -> str:
        return tr(self._lang, f"preset_menu_{normalize_preset_id(pid)}")

    def _on_detect_preset_select(self, choice: str) -> None:
        for pid in PRESET_ORDER:
            if self._detect_preset_label(pid) == choice:
                self._detection_preset_id = pid
                self._apply_detection_preset(pid)
                return

    def _apply_detection_preset(self, pid: str) -> None:
        pid = normalize_preset_id(pid)
        self._detection_preset_id = pid
        pv = PRESETS[pid]
        self._buf.set(str(pv["buffer_sec"]))
        self._stride.set(str(pv["frame_stride"]))
        self._minconf.set(str(pv["min_detection_con"]))
        self._model_sel = int(pv["model_selection"])
        if "include_body_without_face" in pv:
            self._include_body.set(bool(pv["include_body_without_face"]))
        if "body_after_no_face_sec" in pv:
            b = pv["body_after_no_face_sec"]
            if b is None:
                self._body_after_no_face.set("")
            else:
                self._body_after_no_face.set(f"{float(b):g}")
        self._detect_preset_display.set(self._detect_preset_label(pid))

    def _sync_detect_preset_menu_language(self) -> None:
        labels = [self._detect_preset_label(pid) for pid in PRESET_ORDER]
        self._menu_detect_preset.configure(values=labels)
        self._detect_preset_display.set(self._detect_preset_label(self._detection_preset_id))

    def _toggle_console(self) -> None:
        self._console_expanded = not self._console_expanded
        if self._console_expanded:
            self._console_frame.grid(row=4, column=0, sticky="nsew", pady=(0, 6))
            self._btn_console.configure(text=tr(self._lang, "console_toggle_hide"))
        else:
            self._console_frame.grid_remove()
            self._btn_console.configure(text=tr(self._lang, "console_toggle_show"))
        self._cfg["console_expanded"] = self._console_expanded
        _save_config(self._cfg)

    def _apply_resolve_path_overrides(self) -> None:
        import davinci_api as dapi

        xe = (self._resolve_exe.get() or "").strip() or None
        md = (self._resolve_modules.get() or "").strip() or None
        dl = (self._resolve_dll.get() or "").strip() or None
        dapi.configure_resolve_paths(
            resolve_exe=xe,
            scripting_modules_dir=md,
            fusionscript_dll=dl,
        )

    def _settings_card(self, parent: ctk.CTkFrame, title: str) -> ctk.CTkFrame:
        p = self._pal
        card = ctk.CTkFrame(
            parent,
            corner_radius=10,
            border_width=1,
            fg_color=p["panel_elev"],
            border_color=p["border"],
        )
        card.grid_columnconfigure(0, weight=1)
        ttl = ctk.CTkLabel(
            card,
            text=title,
            font=FONT_SECTION,
            fg_color="transparent",
            text_color=p["text"],
            anchor="w",
        )
        ttl.grid(row=0, column=0, sticky="ew", padx=12, pady=(10, 6))
        return card

    def _style_settings_seg(self, seg: ctk.CTkSegmentedButton) -> None:
        p = self._pal
        seg.configure(
            fg_color=p["panel"],
            selected_color=p["cyan_dim"],
            selected_hover_color=p["cyan"],
            unselected_color=p["panel_elev"],
            unselected_hover_color=p["border"],
            text_color=p["text"],
        )

    def _parse_geometry(self, geom: str) -> Optional[Tuple[int, int, int, int]]:
        m = _GEOM_RE.match((geom or "").strip())
        if not m:
            return None
        return int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))

    def _is_geometry_on_screen(self, w: int, h: int, x: int, y: int) -> bool:
        try:
            vx = int(self.winfo_vrootx())
            vy = int(self.winfo_vrooty())
            vw = int(self.winfo_vrootwidth())
            vh = int(self.winfo_vrootheight())
        except tkinter.TclError:
            return True
        margin = 80
        if w < 200 or h < 200:
            return False
        if x + w < vx + margin or x > vx + vw - margin:
            return False
        if y + h < vy + margin or y > vy + vh - margin:
            return False
        return True

    def _apply_geometry(self, geom: str, *, default: str) -> None:
        parsed = self._parse_geometry(geom)
        if parsed and self._is_geometry_on_screen(*parsed):
            w, h, x, y = parsed
            try:
                min_w, min_h = self.minsize()
            except tkinter.TclError:
                min_w, min_h = 760, 640
            w = max(w, min_w)
            h = max(h, min_h)
            self.geometry(f"{w}x{h}+{x}+{y}")
            return
        self.geometry(default)

    def _restore_main_window_geometry(self) -> None:
        geom = str(self._cfg.get("main_window_geometry", "") or "").strip()
        self._apply_geometry(geom, default="1024x880")

    def _place_toplevel_near_parent(
        self, child: ctk.CTkToplevel, *, width: int, height: int, saved_geom: str = ""
    ) -> None:
        parsed = self._parse_geometry(saved_geom)
        if parsed and self._is_geometry_on_screen(*parsed):
            w, h, x, y = parsed
            child.geometry(f"{w}x{h}+{x}+{y}")
            return
        self.update_idletasks()
        px = int(self.winfo_rootx())
        py = int(self.winfo_rooty())
        pw = max(int(self.winfo_width()), 400)
        ph = max(int(self.winfo_height()), 300)
        sw = int(self.winfo_screenwidth())
        sh = int(self.winfo_screenheight())
        x = px + pw + 16
        y = py + 32
        if x + width > sw - 48:
            x = max(24, px - width - 16)
        if y + height > sh - 48:
            y = max(24, sh - height - 48)
        child.geometry(f"{width}x{height}+{x}+{y}")

    def _on_main_configure_maybe_save_geom(self, event: tkinter.Event) -> None:
        if event.widget is not self:
            return
        aid = self._geometry_save_after_id
        if aid is not None:
            try:
                self.after_cancel(aid)
            except (tkinter.TclError, ValueError):
                pass
        self._geometry_save_after_id = self.after(500, self._flush_main_geometry_to_config)

    def _flush_main_geometry_to_config(self) -> None:
        self._geometry_save_after_id = None
        try:
            if self.winfo_exists() and self.winfo_ismapped():
                self._cfg["main_window_geometry"] = self.geometry().strip()
                _save_config(self._cfg)
        except tkinter.TclError:
            pass

    def _open_settings(self) -> None:
        sw = getattr(self, "_settings_win", None)
        if sw is not None and sw.winfo_exists():
            sw.focus_force()
            return

        p = self._pal
        win = ctk.CTkToplevel(self)
        self._settings_win = win
        win.title(tr(self._lang, "settings"))
        win.configure(fg_color=p["bg"])
        win.minsize(520, 560)
        win.transient(self)
        self._place_toplevel_near_parent(
            win,
            width=640,
            height=720,
            saved_geom=str(self._cfg.get("settings_window_geometry", "") or ""),
        )

        win.grid_columnconfigure(0, weight=1)
        win.grid_rowconfigure(1, weight=1)

        top = ctk.CTkFrame(win, fg_color=p["panel"], corner_radius=0, height=52)
        top.grid(row=0, column=0, sticky="ew")
        self._set_title_lbl = ctk.CTkLabel(
            top,
            text=tr(self._lang, "settings"),
            font=FONT_APP_TITLE,
            fg_color="transparent",
            text_color=p["text"],
        )
        self._set_title_lbl.pack(side="left", padx=16, pady=12)

        # Plain CTkFrame (not CTkScrollableFrame): re-configuring a scrollable
        # frame + its internal scrollbar from a <Map> / theme sync can trigger
        # RecursionError on some CustomTkinter + Python versions.
        body = ctk.CTkFrame(win, fg_color=p["bg"])
        body.grid(row=1, column=0, sticky="nsew", padx=12, pady=(10, 8))
        body.grid_columnconfigure(0, weight=1)

        row_ix = 0

        # --- General
        card_g = self._settings_card(body, tr(self._lang, "set_card_general"))
        card_g.grid(row=row_ix, column=0, sticky="ew", pady=(0, 10))
        row_ix += 1

        lang_var = ctk.StringVar(value=self._lang)
        ctk.CTkLabel(
            card_g,
            text=tr(self._lang, "lang"),
            font=FONT_UI,
            fg_color="transparent",
            text_color=p["text"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 4))
        seg_lang = ctk.CTkSegmentedButton(
            card_g, values=["en", "de"], variable=lang_var, font=FONT_UI_SM
        )
        seg_lang.grid(row=2, column=0, sticky="w", padx=12, pady=(0, 12))
        self._style_settings_seg(seg_lang)

        # --- Deliver preset
        card_d = self._settings_card(body, tr(self._lang, "set_card_deliver"))
        card_d.grid(row=row_ix, column=0, sticky="ew", pady=(0, 10))
        row_ix += 1

        ctk.CTkLabel(
            card_d,
            text=tr(self._lang, "set_preset_lbl"),
            font=FONT_UI,
            fg_color="transparent",
            text_color=p["text"],
            anchor="w",
        ).grid(row=1, column=0, sticky="w", padx=12, pady=(0, 4))
        ent_preset_s = ctk.CTkEntry(
            card_d,
            textvariable=self._preset,
            font=FONT_UI_SM,
            height=32,
            fg_color=p["panel"],
            border_color=p["border"],
            text_color=p["text"],
        )
        ent_preset_s.grid(row=2, column=0, sticky="ew", padx=12, pady=(0, 4))
        card_d.grid_columnconfigure(0, weight=1)
        ctk.CTkLabel(
            card_d,
            text=tr(self._lang, "set_preset_hint"),
            font=FONT_HINT,
            fg_color="transparent",
            text_color=p["muted"],
            anchor="w",
            justify="left",
            wraplength=560,
        ).grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))

        # --- Resolve paths
        card_p = self._settings_card(body, tr(self._lang, "set_card_paths"))
        card_p.grid(row=row_ix, column=0, sticky="ew", pady=(0, 10))
        card_p.grid_columnconfigure(0, weight=1)
        row_ix += 1

        settings_entries: list[ctk.CTkEntry] = [ent_preset_s]
        path_browse_btns: list[ctk.CTkButton] = []

        def path_block(
            r: int,
            lbl_key: str,
            hint_key: str,
            var: ctk.StringVar,
            browse_lbl: str,
            browse_cmd,
        ) -> int:
            ctk.CTkLabel(
                card_p,
                text=tr(self._lang, lbl_key),
                font=FONT_UI,
                fg_color="transparent",
                text_color=p["text"],
                anchor="w",
            ).grid(row=r, column=0, sticky="w", padx=12, pady=(8, 2))
            inner = ctk.CTkFrame(card_p, fg_color="transparent")
            inner.grid(row=r + 1, column=0, sticky="ew", padx=8, pady=(0, 2))
            inner.grid_columnconfigure(0, weight=1)
            ent = ctk.CTkEntry(
                inner,
                textvariable=var,
                font=FONT_UI_SM,
                height=32,
                fg_color=p["panel"],
                border_color=p["border"],
                text_color=p["text"],
            )
            ent.grid(row=0, column=0, sticky="ew", padx=4)
            settings_entries.append(ent)
            bb = ctk.CTkButton(
                inner,
                text=browse_lbl,
                width=100,
                command=browse_cmd,
                **self._button_kw("ghost"),
            )
            bb.grid(row=0, column=1, padx=4)
            path_browse_btns.append(bb)
            ctk.CTkLabel(
                card_p,
                text=tr(self._lang, hint_key),
                font=FONT_HINT,
                fg_color="transparent",
                text_color=p["muted"],
                anchor="w",
                justify="left",
                wraplength=560,
            ).grid(row=r + 2, column=0, sticky="ew", padx=12, pady=(0, 6))
            return r + 3

        pr = 1

        def browse_exe() -> None:
            f = filedialog.askopenfilename(
                parent=win,
                title=tr(self._lang, "set_exe_lbl"),
                filetypes=[("Resolve", "Resolve.exe"), ("Executables", "*.exe"), ("All", "*.*")],
            )
            if f:
                self._resolve_exe.set(f)

        pr = path_block(
            pr,
            "set_exe_lbl",
            "set_exe_hint",
            self._resolve_exe,
            tr(self._lang, "set_browse_exe"),
            browse_exe,
        )

        def browse_mod() -> None:
            d = filedialog.askdirectory(parent=win, title=tr(self._lang, "set_modules_lbl"))
            if d:
                self._resolve_modules.set(d)

        pr = path_block(
            pr,
            "set_modules_lbl",
            "set_modules_hint",
            self._resolve_modules,
            tr(self._lang, "set_browse_dir"),
            browse_mod,
        )

        def browse_dll() -> None:
            f = filedialog.askopenfilename(
                parent=win,
                title=tr(self._lang, "set_dll_lbl"),
                filetypes=[("DLL", "*.dll"), ("All", "*.*")],
            )
            if f:
                self._resolve_dll.set(f)

        pr = path_block(
            pr,
            "set_dll_lbl",
            "set_dll_hint",
            self._resolve_dll,
            tr(self._lang, "set_browse_dll"),
            browse_dll,
        )

        ctk.CTkLabel(
            card_p,
            text=tr(self._lang, "set_paths_footer"),
            font=FONT_HINT,
            fg_color="transparent",
            text_color=p["muted"],
            anchor="w",
            justify="left",
            wraplength=560,
        ).grid(row=pr, column=0, sticky="ew", padx=12, pady=(4, 8))
        pr += 1

        def clear_paths() -> None:
            self._resolve_exe.set("")
            self._resolve_modules.set("")
            self._resolve_dll.set("")

        btn_clear_paths = ctk.CTkButton(
            card_p,
            text=tr(self._lang, "set_clear_paths"),
            command=clear_paths,
            **self._button_kw("ghost"),
        )
        btn_clear_paths.grid(row=pr, column=0, sticky="w", padx=12, pady=(0, 12))
        path_browse_btns.append(btn_clear_paths)

        # --- Bottom actions
        bot = ctk.CTkFrame(win, fg_color=p["panel_elev"], corner_radius=0)
        bot.grid(row=2, column=0, sticky="ew", pady=0)
        inner_b = ctk.CTkFrame(bot, fg_color="transparent")
        inner_b.pack(side="right", padx=12, pady=12)

        def close_settings() -> None:
            try:
                if win.winfo_exists():
                    self._cfg["settings_window_geometry"] = win.geometry().strip()
                    _save_config(self._cfg)
            except tkinter.TclError:
                pass
            self._settings_theme_hook = None
            self._settings_win = None
            win.destroy()

        def save() -> None:
            self._lang = lang_var.get() or "en"
            self._cfg["lang"] = self._lang
            self._cfg["render_preset"] = self._preset.get().strip()
            self._cfg["resolve_exe"] = self._resolve_exe.get().strip()
            self._cfg["resolve_scripting_modules"] = self._resolve_modules.get().strip()
            self._cfg["resolve_fusionscript_dll"] = self._resolve_dll.get().strip()
            _save_config(self._cfg)
            self._apply_resolve_path_overrides()
            self._relabel_all()
            close_settings()

        btn_cancel = ctk.CTkButton(
            inner_b,
            text=tr(self._lang, "cancel"),
            command=close_settings,
            width=120,
            **self._button_kw("ghost"),
        )
        btn_cancel.pack(side="right", padx=(8, 0))
        btn_save = ctk.CTkButton(
            inner_b,
            text=tr(self._lang, "save_close"),
            command=save,
            width=140,
            **self._button_kw("primary_emphasis"),
        )
        btn_save.pack(side="right")

        win.protocol("WM_DELETE_WINDOW", close_settings)

        def _sync_settings_theme() -> None:
            if not win.winfo_exists():
                return
            p2 = self._pal
            win.configure(fg_color=p2["bg"])
            top.configure(fg_color=p2["panel"])
            self._set_title_lbl.configure(
                text=tr(self._lang, "settings"),
                text_color=p2["text"],
            )
            body.configure(fg_color=p2["bg"])
            bot.configure(fg_color=p2["panel_elev"])
            for w in (card_g, card_d, card_p):
                w.configure(fg_color=p2["panel_elev"], border_color=p2["border"])
            self._style_settings_seg(seg_lang)
            for ent in settings_entries:
                ent.configure(
                    fg_color=p2["panel"],
                    border_color=p2["border"],
                    text_color=p2["text"],
                )
            btn_cancel.configure(**self._button_kw("ghost"))
            btn_save.configure(**self._button_kw("primary_emphasis"))
            for b in path_browse_btns:
                b.configure(**self._button_kw("ghost"))
            for card in (card_g, card_d, card_p):
                for ch in card.winfo_children():
                    if isinstance(ch, ctk.CTkLabel):
                        fn = ch.cget("font")
                        muted = isinstance(fn, tuple) and len(fn) >= 2 and fn[1] == FONT_HINT[1]
                        ch.configure(text_color=p2["muted"] if muted else p2["text"])

        self._settings_theme_hook = _sync_settings_theme

    def _relabel_all(self) -> None:
        self.title(tr(self._lang, "app_title"))
        self._lbl_title.configure(text=tr(self._lang, "app_title"))
        self._lbl_drop.configure(text=tr(self._lang, "drop_hint"))
        self._btn_browse.configure(text=tr(self._lang, "browse"))
        self._lbl_params_title.configure(text=tr(self._lang, "card_params"))
        self._lbl_detect_preset.configure(text=tr(self._lang, "lbl_detect_preset"))
        self._hint_detect_preset.configure(text=tr(self._lang, "hint_detect_preset"))
        self._sync_detect_preset_menu_language()
        self._lbl_act_title.configure(text=tr(self._lang, "card_actions"))
        self._btn_analyze.configure(text=tr(self._lang, "analyze"))
        self._btn_export.configure(text=tr(self._lang, "export"))
        self._btn_resolve.configure(text=tr(self._lang, "send_resolve"))
        self._sw_render.configure(text=tr(self._lang, "render_after"))
        self._lbl_out.configure(text=tr(self._lang, "lbl_outdir"))
        self._btn_outbrowse.configure(text=tr(self._lang, "browse_out"))
        self._lbl_preset.configure(text=tr(self._lang, "lbl_preset"))
        self._hint_preset.configure(text=tr(self._lang, "hint_preset"))
        for name, lk, hk in (
            ("buf", "lbl_buffer", "hint_buffer"),
            ("stride", "lbl_stride", "hint_stride"),
            ("conf", "lbl_minconf", "hint_minconf"),
            ("maxw", "lbl_detect_max_width", "hint_detect_max_width"),
            ("bodygate", "lbl_body_after_no_face", "hint_body_after_no_face"),
        ):
            getattr(self, f"_pl_{name}_lbl").configure(text=tr(self._lang, lk))
            getattr(self, f"_pl_{name}_tip").configure(text=tr(self._lang, hk))
        self._chk_include_body.configure(text=tr(self._lang, "lbl_include_body"))
        self._hint_include_body.configure(text=tr(self._lang, "hint_include_body"))
        self._btn_settings.configure(text=tr(self._lang, "settings"))
        self._btn_console.configure(
            text=tr(self._lang, "console_toggle_hide" if self._console_expanded else "console_toggle_show")
        )

    # -------------------------------------------------------------- actions
    def _browse_video(self) -> None:
        p = filedialog.askopenfilename(
            parent=self,
            title=tr(self._lang, "browse"),
            filetypes=[
                ("Video", "*.mp4 *.mkv *.mov *.avi *.webm *.m4v"),
                ("All files", "*.*"),
            ],
        )
        if p:
            self._set_video(p)

    def _browse_outdir(self) -> None:
        p = filedialog.askdirectory(parent=self, title=tr(self._lang, "lbl_outdir"))
        if p:
            self._outdir.set(p)

    def _set_video(self, path: str) -> None:
        self._video_path = os.path.abspath(path)
        self._segments.clear()
        self._analysis_meta = {}
        self._ent_path.configure(state="normal")
        self._ent_path.delete(0, "end")
        self._ent_path.insert(0, self._video_path)
        self._ent_path.configure(state="readonly")
        self._log(f"Video: {self._video_path}")

    def _parse_float(self, var: ctk.StringVar, default: float) -> float:
        try:
            return float((var.get() or "").strip().replace(",", "."))
        except ValueError:
            return default

    def _parse_int(self, var: ctk.StringVar, default: int) -> int:
        try:
            return int((var.get() or "").strip())
        except ValueError:
            return default

    def _parse_body_after_no_face_sec(self) -> Optional[float]:
        raw = (self._body_after_no_face.get() or "").strip()
        if not raw:
            return None
        try:
            return max(0.05, float(raw.replace(",", ".")))
        except ValueError:
            return None

    def _persist_params(self) -> None:
        self._cfg.update(
            {
                "buffer_sec": self._parse_float(self._buf, 0.5),
                "frame_stride": self._parse_int(self._stride, 5),
                "min_detection_con": self._parse_float(self._minconf, 0.5),
                "detect_max_width": max(0, self._parse_int(self._detect_max_width, 0)),
                "include_body_without_face": bool(self._include_body.get()),
                "body_after_no_face_sec": self._parse_body_after_no_face_sec(),
                "detection_preset": self._detection_preset_id,
                "model_selection": int(self._model_sel),
                "output_dir": self._outdir.get().strip(),
                "render_preset": self._preset.get().strip(),
                "lang": self._lang,
                "console_expanded": self._console_expanded,
                "resolve_exe": self._resolve_exe.get().strip(),
                "resolve_scripting_modules": self._resolve_modules.get().strip(),
                "resolve_fusionscript_dll": self._resolve_dll.get().strip(),
                "main_window_geometry": str(self._cfg.get("main_window_geometry", "") or "").strip(),
                "settings_window_geometry": str(
                    self._cfg.get("settings_window_geometry", "") or ""
                ).strip(),
            }
        )
        _save_config(self._cfg)

    def _log(self, msg: str) -> None:
        self._txt_log.configure(state="normal")
        self._txt_log.insert("end", msg + "\n")
        self._txt_log.see("end")
        self._txt_log.configure(state="disabled")

    def _enqueue_log(self, msg: str) -> None:
        self._log_q.put(msg)

    def _poll_log_queue(self) -> None:
        try:
            while True:
                msg = self._log_q.get_nowait()
                self._log(msg)
        except queue.Empty:
            pass
        self.after(120, self._poll_log_queue)

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        for b in (
            self._btn_analyze,
            self._btn_export,
            self._btn_resolve,
            self._btn_browse,
            self._btn_outbrowse,
        ):
            b.configure(state=state)
        if hasattr(self, "_menu_detect_preset"):
            self._menu_detect_preset.configure(state=state)
        if hasattr(self, "_chk_include_body"):
            self._chk_include_body.configure(state=state)

    def _start_analyze(self) -> None:
        if self._busy:
            return
        if not self._video_path:
            messagebox.showwarning(tr(self._lang, "warn"), tr(self._lang, "no_video"), parent=self)
            return
        self._persist_params()
        buf = max(0.0, self._parse_float(self._buf, 0.5))
        stride = max(1, self._parse_int(self._stride, 5))
        conf = min(1.0, max(0.05, self._parse_float(self._minconf, 0.5)))
        model_sel = 1 if int(getattr(self, "_model_sel", 1)) != 0 else 0
        dmw = max(0, self._parse_int(self._detect_max_width, 0))
        inc_body = bool(self._include_body.get())
        bg_sec = self._parse_body_after_no_face_sec()
        vp = self._video_path

        def worker() -> None:
            try:

                def prog(fc: int, total: int, sec: float) -> None:
                    pct = (100.0 * fc / total) if total else 0.0
                    self._enqueue_log(f"Progress {pct:.0f}% — t≈{sec:.1f}s")

                segs, ameta = analyze_face_segments(
                    vp,
                    buffer_sec=buf,
                    frame_stride=stride,
                    min_detection_con=conf,
                    model_selection=model_sel,
                    detect_max_width=dmw,
                    include_body_without_face=inc_body,
                    body_after_no_face_sec=bg_sec,
                    log=self._enqueue_log,
                    progress=prog,
                )

                def _apply_result(s: List[Tuple[float, float]], meta: Dict[str, Any]) -> None:
                    self._segments = list(s)
                    self._analysis_meta = dict(meta)
                    self._lbl_status.configure(text=f"{len(s)} segments")
                    self._log(
                        tr(
                            self._lang,
                            "log_analyze_summary",
                            n=len(s),
                            w=int(meta.get("source_width") or 0),
                            h=int(meta.get("source_height") or 0),
                            fps=float(meta.get("analysis_fps") or 0.0),
                        )
                    )

                self.after(0, lambda s=list(segs), m=dict(ameta): _apply_result(s, m))
            except Exception as e:
                tb = traceback.format_exc()
                self._enqueue_log(tb)
                err_msg = str(e)
                self.after(
                    0,
                    lambda m=err_msg: messagebox.showerror(
                        tr(self._lang, "error"), m, parent=self
                    ),
                )
            finally:
                self.after(0, lambda: self._set_busy(False))

        self._set_busy(True)
        self._lbl_status.configure(text="…")
        threading.Thread(target=worker, daemon=True).start()

    def _export_files(self) -> None:
        if not self._segments:
            messagebox.showwarning(tr(self._lang, "warn"), tr(self._lang, "no_segments"), parent=self)
            return
        if not self._video_path:
            messagebox.showwarning(tr(self._lang, "warn"), tr(self._lang, "no_video"), parent=self)
            return
        self._persist_params()
        import cv2

        meta = getattr(self, "_analysis_meta", {}) or {}
        fps = float(meta.get("analysis_fps") or 0.0)
        if fps <= 0:
            cap = cv2.VideoCapture(self._video_path)
            fps = float(cap.get(cv2.CAP_PROP_FPS) or 25.0)
            cap.release()

        out_base = self._outdir.get().strip() or os.path.dirname(self._video_path)
        os.makedirs(out_base, exist_ok=True)
        stem = Path(self._video_path).stem
        edl_path = os.path.join(out_base, f"{stem}_faces.edl")
        csv_path = os.path.join(out_base, f"{stem}_faces.csv")
        write_face_segments_edl(self._video_path, self._segments, edl_path, fps)
        write_segments_csv(self._segments, csv_path)
        messagebox.showinfo(
            tr(self._lang, "app_title"),
            tr(self._lang, "exported", paths=f"{edl_path}\n{csv_path}"),
            parent=self,
        )

    def _start_resolve(self) -> None:
        if self._busy:
            messagebox.showinfo(tr(self._lang, "warn"), tr(self._lang, "busy"), parent=self)
            return
        if not self._segments:
            messagebox.showwarning(tr(self._lang, "warn"), tr(self._lang, "no_segments"), parent=self)
            return
        if not self._video_path:
            messagebox.showwarning(tr(self._lang, "warn"), tr(self._lang, "no_video"), parent=self)
            return
        self._persist_params()
        vp = self._video_path
        segs = list(self._segments)
        out_dir = self._outdir.get().strip() or os.path.dirname(vp)
        preset = self._preset.get().strip()
        do_render = bool(self._render_after.get())
        base = Path(vp).stem
        meta = getattr(self, "_analysis_meta", {}) or {}

        def worker() -> None:
            try:
                from davinci_api import ResolveError, scripting_thread
                from resolve_pipeline import run_resolve_face_job

                def status(msg: str) -> None:
                    self._enqueue_log(msg)

                with scripting_thread():
                    run_resolve_face_job(
                        vp,
                        segs,
                        output_dir=out_dir,
                        output_basename=f"{base}_facecut",
                        preset_name=preset or None,
                        do_render=do_render,
                        log=status,
                        analysis_fps=float(meta["analysis_fps"])
                        if meta.get("analysis_fps")
                        else None,
                        analysis_width=int(meta["source_width"])
                        if meta.get("source_width")
                        else None,
                        analysis_height=int(meta["source_height"])
                        if meta.get("source_height")
                        else None,
                    )
                self.after(
                    0,
                    lambda: messagebox.showinfo(
                        tr(self._lang, "app_title"),
                        tr(self._lang, "resolve_done"),
                        parent=self,
                    ),
                )
            except Exception as e:
                tb = traceback.format_exc()
                self._enqueue_log(tb)
                err_msg = str(e)
                self.after(
                    0,
                    lambda m=err_msg: messagebox.showerror(
                        tr(self._lang, "error"), m, parent=self
                    ),
                )
            finally:
                self.after(0, lambda: self._set_busy(False))

        self._set_busy(True)
        threading.Thread(target=worker, daemon=True).start()

    def _on_close(self) -> None:
        try:
            if self.winfo_exists():
                self._cfg["main_window_geometry"] = self.geometry().strip()
        except tkinter.TclError:
            pass
        self._persist_params()
        self.destroy()

    # ------------------------------------------------------------- palette
    def _on_appearance(self) -> None:
        mode = (self._appearance.get() or "dark").strip().lower()
        if mode == "light":
            self._pal = dict(PALETTE_LIGHT)
            ctk.set_appearance_mode("light")
        else:
            self._pal = dict(PALETTE_DARK)
            ctk.set_appearance_mode("dark")
        self._apply_palette()
        hook = getattr(self, "_settings_theme_hook", None)
        if callable(hook):
            hook()

    def _apply_palette(self) -> None:
        p = self._pal
        self.configure(fg_color=p["bg"])
        self._frame_top.configure(fg_color=p["panel"])
        self._body.configure(fg_color=p["bg"])
        self._bar.configure(fg_color=p["panel_elev"])
        for card in (self._card_drop, self._card_params, self._card_act, self._console_frame):
            card.configure(fg_color=p["panel_elev"], border_color=p["border"])
        self._lbl_title.configure(text_color=p["text"])
        self._lbl_status.configure(text_color=p["muted"])
        self._lbl_drop.configure(text_color=p["text"])
        self._ent_path.configure(fg_color=p["panel"], border_color=p["border"], text_color=p["text"])
        self._btn_browse.configure(**self._button_kw("ghost"))
        self._btn_settings.configure(**self._button_kw("ghost"))
        self._lbl_params_title.configure(text_color=p["text"])
        self._lbl_detect_preset.configure(text_color=p["text"])
        self._hint_detect_preset.configure(text_color=p["muted"])
        self._menu_detect_preset.configure(
            fg_color=p["panel"],
            button_color=p["panel_elev"],
            button_hover_color=p["border"],
            dropdown_fg_color=p["panel_elev"],
            dropdown_hover_color=p["border"],
            text_color=p["text"],
            dropdown_text_color=p["text"],
        )
        self._lbl_act_title.configure(text_color=p["text"])
        self._btn_analyze.configure(**self._button_kw("primary_emphasis"))
        self._btn_export.configure(**self._button_kw("ghost"))
        self._btn_resolve.configure(**self._button_kw("ghost"))
        self._sw_render.configure(
            text_color=p["text"],
            progress_color=p["cyan"],
            button_color=p["panel"],
            button_hover_color=p["panel_elev"],
            fg_color=p["panel_elev"],
        )
        self._lbl_out.configure(text_color=p["text"])
        self._ent_outdir.configure(fg_color=p["panel"], border_color=p["border"], text_color=p["text"])
        self._btn_outbrowse.configure(**self._button_kw("ghost"))
        self._lbl_preset.configure(text_color=p["text"])
        self._ent_preset.configure(fg_color=p["panel"], border_color=p["border"], text_color=p["text"])
        self._hint_preset.configure(text_color=p["muted"])
        for name in ("buf", "stride", "conf", "maxw", "bodygate"):
            getattr(self, f"_pl_{name}_lbl").configure(text_color=p["text"])
            getattr(self, f"_pl_{name}_ent").configure(
                fg_color=p["panel"], border_color=p["border"], text_color=p["text"]
            )
            getattr(self, f"_pl_{name}_tip").configure(text_color=p["muted"])
        self._chk_include_body.configure(
            fg_color=p["cyan_dim"],
            hover_color=p["cyan"],
            border_color=p["border"],
            text_color=p["text"],
            checkmark_color=p["text"],
        )
        self._hint_include_body.configure(text_color=p["muted"])
        self._card_act_spacer.configure(fg_color="transparent")
        self._btn_console.configure(**self._button_kw("ghost"))
        self._txt_log.configure(
            fg_color=p["bg"],
            border_color=p["border"],
            text_color=p["text"],
            scrollbar_button_color=p["panel_elev"],
            scrollbar_button_hover_color=p["border"],
        )
        self._seg.configure(
            fg_color=p["panel"],
            selected_color=p["cyan_dim"],
            selected_hover_color=p["cyan"],
            unselected_color=p["panel_elev"],
            unselected_hover_color=p["border"],
            text_color=p["text"],
        )
        self._lbl_dnd.configure(text_color=p["muted"])

    def _button_kw(
        self,
        variant: str = "ghost",
        *,
        height: int = BTN_H,
        font: tuple | None = None,
        width: int | None = None,
    ) -> dict[str, Any]:
        p = self._pal
        kw: dict[str, Any] = dict(
            corner_radius=BTN_RADIUS,
            font=font or FONT_BTN,
            height=height,
            border_width=2,
            border_color=p["btn_rim"],
        )
        if width is not None:
            kw["width"] = width
        if variant == "ghost":
            kw.update(fg_color=p["panel_elev"], hover_color=p["border"], text_color=p["text"])
        elif variant == "primary_emphasis":
            kw.update(
                fg_color=p["cyan_dim"],
                hover_color=p["cyan"],
                text_color=p["text"],
                border_color=p["primary_border"],
                font=FONT_BTN_PRIMARY,
            )
        return kw


def main() -> None:
    app = FaceCutApp()
    app.mainloop()


if __name__ == "__main__":
    main()
