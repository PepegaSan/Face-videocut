"""Write a simple CMX EDL for DaVinci Resolve (face segments on one reel)."""

from __future__ import annotations

import os
from typing import List, Tuple


def seconds_to_timecode(seconds: float, fps: float) -> str:
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = int(seconds % 60)
    f = int(round((seconds - int(seconds)) * fps))
    fi = int(fps) if fps >= 1 else int(round(fps))
    if f >= fi:
        f = fi - 1
    return f"{h:02d}:{m:02d}:{s:02d}:{f:02d}"


def write_face_segments_edl(
    video_path: str,
    segments: List[Tuple[float, float]],
    out_path: str,
    fps: float,
) -> None:
    """Write an EDL where each event is one face-visible range on the source clip.

    Record timeline is concatenated so Resolve can import as a single cut list.
    """
    base = os.path.basename(video_path)
    lines = [
        "TITLE: Face segments",
        "FCM: NON-DROP FRAME",
        "",
    ]
    if fps <= 0:
        fps = 25.0

    rec = 0.0
    ev = 1
    for start_sec, end_sec in segments:
        if end_sec <= start_sec:
            continue
        src_in = seconds_to_timecode(start_sec, fps)
        src_out = seconds_to_timecode(end_sec, fps)
        rec_in = seconds_to_timecode(rec, fps)
        dur = end_sec - start_sec
        rec += dur
        rec_out = seconds_to_timecode(rec, fps)
        lines.append(
            f"{ev:03d}  AX       AA/V  C        {src_in} {src_out} {rec_in} {rec_out}"
        )
        lines.append(f"* FROM CLIP NAME: {base}")
        lines.append("* CLIP COLOR: Green")
        lines.append(" |C:ResolveColorGreen |M:FACE_OK |D:1")
        lines.append("")
        ev += 1

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))


def write_segments_csv(
    segments: List[Tuple[float, float]],
    out_path: str,
) -> None:
    import csv

    out_dir = os.path.dirname(os.path.abspath(out_path))
    if out_dir:
        os.makedirs(out_dir, exist_ok=True)
    with open(out_path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        for s, e in segments:
            w.writerow([round(s, 3), round(e, 3), "face"])
