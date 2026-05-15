"""Build a Resolve timeline from face segments (uses davinci_api patterns)."""

from __future__ import annotations

import os
import time
from typing import Callable, List, Optional, Tuple, Any

from davinci_api import (
    ResolveError,
    apply_project_timeline_settings,
    cleanup_timelines,
    connect_resolve,
    list_render_presets,
    render_with_preset,
    to_forward,
)

LogFn = Optional[Callable[[str], None]]


def _append_results_ok(res: Any) -> bool:
    """Resolve returns a list of TimelineItem from AppendToTimeline — not a bool."""
    if not isinstance(res, list) or len(res) == 0:
        return False
    return any(x is not None for x in res)


def _append_one_slice(
    media_pool: Any,
    clip: Any,
    start_f: int,
    end_f: int,
    record_f: int | None,
    log: LogFn,
    seg_label: str,
) -> bool:
    """Try a few dict shapes — some Resolve builds need an explicit ``trackIndex``.

    If ``record_f`` is ``None``, ``recordFrame`` is omitted so Resolve appends after the
    previous clip (avoids 1-frame gaps from manual ``rec`` vs Resolve's clip length).

    **Never** pass ``mediaType: 1`` here — in Resolve's API that means **video only** and
    drops linked audio from the Media Pool clip. Omit ``mediaType`` so video+audio follow
    the normal linked behaviour.
    """
    if record_f is None:
        attempts: tuple[dict[str, Any], ...] = (
            {
                "mediaPoolItem": clip,
                "startFrame": start_f,
                "endFrame": end_f,
                "trackIndex": 1,
            },
            {
                "mediaPoolItem": clip,
                "startFrame": start_f,
                "endFrame": end_f,
            },
        )
    else:
        attempts = (
            {
                "mediaPoolItem": clip,
                "startFrame": start_f,
                "endFrame": end_f,
                "recordFrame": record_f,
                "trackIndex": 1,
            },
            {
                "mediaPoolItem": clip,
                "startFrame": start_f,
                "endFrame": end_f,
                "recordFrame": record_f,
            },
        )
    last: Any = None
    for pl in attempts:
        try:
            last = media_pool.AppendToTimeline([pl])
        except Exception as ex:  # pragma: no cover
            last = ex
            if log:
                log(f"AppendToTimeline exception ({seg_label}): {ex!r}")
            continue
        if _append_results_ok(last):
            return True
        if log:
            rec_s = "auto" if record_f is None else str(record_f)
            log(
                f"AppendToTimeline failed for {seg_label} (start={start_f}, end={end_f}, "
                f"record={rec_s}), last API result={last!r}"
            )
    return False


def _parse_fps(fps_raw: Any) -> float:
    """Resolve may return FPS as str, float, or int depending on version/API."""
    if fps_raw is None:
        return 25.0
    if isinstance(fps_raw, (int, float)):
        try:
            v = float(fps_raw)
            return v if v > 0 else 25.0
        except (TypeError, ValueError):
            return 25.0
    s = str(fps_raw).strip()
    if not s:
        return 25.0
    try:
        v = float(s.split()[0])
        return v if v > 0 else 25.0
    except (TypeError, ValueError, IndexError):
        return 25.0


def append_segments_to_timeline(
    project: Any,
    media_pool: Any,
    clip: Any,
    segments: List[Tuple[float, float]],
    *,
    timeline_fps: float,
    timeline_name_prefix: str = "AutoFace_",
    log: LogFn = None,
) -> Any:
    """Create a new timeline and append one clip slice per segment. Returns timeline.

    ``timeline_fps`` must match the project's timeline frame rate (use ``GetSetting``
    readback after :func:`apply_project_timeline_settings`) so in/out frames match Resolve.
    """
    fps = float(timeline_fps) if timeline_fps and timeline_fps > 0 else _parse_fps(
        clip.GetClipProperty("FPS") or "25"
    )
    clip_fps_meta = _parse_fps(clip.GetClipProperty("FPS") or "25")
    try:
        total_frames = int(float(clip.GetClipProperty("Frames") or 0))
    except (TypeError, ValueError):
        total_frames = 0

    tl_name = f"{timeline_name_prefix}{int(time.time())}"
    timeline = media_pool.CreateEmptyTimeline(tl_name)
    if not timeline:
        raise ResolveError("CreateEmptyTimeline returned None.")
    project.SetCurrentTimeline(timeline)

    # New timelines often start at a non-zero record frame (e.g. timecode 01:00:00:00).
    # Using recordFrame=0 then places clips before the visible range or no-ops.
    try:
        base_record = int(timeline.GetStartFrame())
    except Exception:
        base_record = 0

    if log:
        if abs(clip_fps_meta - fps) > 0.05:
            log(
                f"Timeline {tl_name!r} — frame math uses timeline FPS={fps:.6g} "
                f"(clip metadata FPS={clip_fps_meta:.6g}); source frames cap={total_frames or 'unknown'}, "
                f"base record frame={base_record}."
            )
        else:
            log(
                f"Timeline {tl_name!r} — FPS={fps:.6g} (clip metadata aligned), "
                f"source frames cap={total_frames or 'unknown'}, base record frame={base_record}."
            )
        log(
            "Append strategy: first slice uses explicit recordFrame at timeline start; "
            "following slices omit recordFrame so Resolve stacks them without 1-frame gaps."
        )

    rec = 0
    placed = 0
    first_append_call = True
    for t0, t1 in segments:
        if t1 <= t0:
            continue
        # Segment times (t0, t1) come from face_analysis using current_time = frame_index / fps
        # at *stride* samples — t1 is the start time of the last face frame in the segment, not
        # the instant after that frame. Inclusive last source frame index is round(t1 * fps), not ...-1.
        start_f = max(0, int(round(t0 * fps)))
        end_f = max(start_f, int(round(t1 * fps)))
        if total_frames > 0:
            start_f = min(start_f, total_frames - 1)
            end_f = min(end_f, total_frames - 1)
        if end_f < start_f:
            continue
        chunk = end_f - start_f + 1
        # First AppendToTimeline call: anchor with recordFrame at timeline start. Every later
        # call: omit recordFrame so Resolve appends flush after the prior clip. Manual
        # recordFrame += duration often disagrees with Resolve by one frame → black gaps.
        record_f: int | None = (base_record + rec) if first_append_call else None
        seg_label = f"{t0:.2f}–{t1:.2f}s"
        if _append_one_slice(media_pool, clip, start_f, end_f, record_f, log, seg_label):
            placed += 1
        first_append_call = False
        rec += chunk

    if log:
        log(
            f"Timeline {tl_name!r} — placed {placed} cut(s) on V1 ({placed} clip slice(s)), "
            f"{rec} record frames from {len(segments)} segment row(s) in the list."
        )

    if placed == 0 and any(t1 > t0 for t0, t1 in segments):
        raise ResolveError(
            "AppendToTimeline placed no clips on the new timeline. Common causes: "
            "(1) another timeline in the project locks a different frame rate — "
            "delete or change it, then retry; "
            "(2) clip metadata (Frames/FPS) missing so all in/out pairs were skipped. "
            f"Open the Edit page and look for timeline {tl_name!r}."
        )
    return timeline


def run_resolve_face_job(
    video_path: str,
    segments: List[Tuple[float, float]],
    *,
    output_dir: str,
    output_basename: str,
    preset_name: Optional[str],
    do_render: bool,
    log: LogFn = None,
    analysis_fps: Optional[float] = None,
    analysis_width: Optional[int] = None,
    analysis_height: Optional[int] = None,
) -> None:
    """Import clip, match project settings, append face segments, optional render.

    Pass ``analysis_fps`` / dimensions from :func:`face_analysis.analyze_face_segments`
    so timeline FPS can follow the decoder when Resolve's clip metadata disagrees.
    """

    def _l(msg: str) -> None:
        if log:
            log(msg)

    _resolve, project, media_pool, _root = connect_resolve(
        status_callback=_l,
        auto_launch=True,
    )

    paths = [to_forward(os.path.abspath(video_path))]
    clips = media_pool.ImportMedia(paths)
    if not clips:
        raise ResolveError("ImportMedia returned no clips.")
    clip = clips[0]

    time.sleep(0.35)

    removed = cleanup_timelines(project, media_pool, name_prefix="AutoFace_")
    if removed and log:
        _l(f"Removed {removed} old AutoFace_ timeline(s).")

    fps_s = clip.GetClipProperty("FPS") or "25"
    res_s = clip.GetClipProperty("Resolution") or "1920x1080"
    clip_fps_f = _parse_fps(fps_s)
    fps_for_apply: Any = fps_s
    if analysis_fps and analysis_fps > 0 and abs(clip_fps_f - float(analysis_fps)) > 0.05:
        fps_for_apply = float(analysis_fps)
        _l(
            f"FPS: Resolve clip metadata ≈{clip_fps_f:.6g}, face scan (OpenCV) used {float(analysis_fps):.6g} — "
            f"applying scan rate to project timeline so cut frames match the analysis."
        )
    w, h, applied_fps = apply_project_timeline_settings(project, fps_for_apply, res_s)
    timeline_fps = _parse_fps(applied_fps)
    readback_mismatch = (
        analysis_fps
        and analysis_fps > 0
        and abs(timeline_fps - float(analysis_fps)) > 0.05
    )
    _l(
        f"Project timeline format: {int(w)}×{int(h)} @ {applied_fps!r} (readback → {timeline_fps:.6g} fps for cuts). "
        f"Resolve master clip reports resolution {res_s!r}, FPS raw {fps_s!r}."
    )
    if analysis_width and analysis_height:
        _l(
            f"Decoder during scan: ≈{int(analysis_width)}×{int(analysis_height)} — "
            f"compare to Resolve clip resolution above."
        )
    if readback_mismatch:
        _l(
            f"Warning: timeline FPS read back as {timeline_fps:.6g} but scan used {float(analysis_fps):.6g}. "
            f"Cuts use readback rate; if another timeline locked the project FPS, remove it or match its rate."
        )

    ncuts = len([1 for a, b in segments if b > a])
    _l(f"Building timeline: {ncuts} segment(s) → up to {ncuts} consecutive clip slices on V1.")

    append_segments_to_timeline(
        project,
        media_pool,
        clip,
        segments,
        timeline_fps=timeline_fps,
        log=log,
    )

    if not do_render:
        _l("Timeline ready (render skipped).")
        return

    out_dir = output_dir.strip() or os.path.dirname(os.path.abspath(video_path))
    os.makedirs(out_dir, exist_ok=True)

    presets = list_render_presets(project)
    chosen = preset_name.strip() if preset_name else None
    if chosen and chosen not in presets and log:
        _l(
            f"Preset {chosen!r} not in live list ({len(presets)} presets) — "
            "render_with_preset will try fallbacks."
        )

    render_with_preset(
        project,
        output_dir=out_dir,
        output_name=output_basename or "facecut_output",
        preset_name=chosen if chosen else None,
        status_callback=_l,
    )
