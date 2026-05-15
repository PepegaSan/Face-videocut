"""Face-visible segment detection (cvzone / MediaPipe), inspired by Facerec Medipipe."""

from __future__ import annotations

import contextlib
import os
import sys
from typing import Any, Callable, Dict, Iterator, List, Optional, Tuple

ProgressCb = Optional[Callable[[int, int, float], None]]  # frame, total_frames, seconds
LogCb = Optional[Callable[[str], None]]

# Default body gate = max(1s, buffer_sec * this) when the body-delay field is left empty.
BODY_GATE_BUFFER_MULT = 2.5


def _default_body_after_no_face_sec(buffer_sec: float) -> float:
    return max(1.0, float(buffer_sec) * BODY_GATE_BUFFER_MULT)


def _log(log: LogCb, msg: str) -> None:
    if log:
        log(msg)


def _quiet_mediapipe_native_logs() -> None:
    """Reduce TFLite / absl stderr spam (harmless INFO/WARN). Set only if caller did not export overrides."""
    os.environ.setdefault("TF_CPP_MIN_LOG_LEVEL", "3")
    os.environ.setdefault("GLOG_minloglevel", "2")
    os.environ.setdefault("GRPC_VERBOSITY", "ERROR")
    os.environ.setdefault("ABSL_MIN_LOGLEVEL", "2")


@contextlib.contextmanager
def _stderr_to_devnull() -> Iterator[None]:
    """Send process stderr (fd 2) to the null device while native code chatters (Windows + POSIX)."""
    try:
        fd = sys.stderr.fileno()
    except (AttributeError, OSError):
        yield
        return
    try:
        saved = os.dup(fd)
    except OSError:
        yield
        return
    dn = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(dn, fd)
        yield
    finally:
        try:
            os.dup2(saved, fd)
        except OSError:
            pass
        try:
            os.close(saved)
        except OSError:
            pass
        try:
            os.close(dn)
        except OSError:
            pass


def _upper_body_visible_from_pose(pose_landmarks: Any, *, min_vis: float = 0.42) -> bool:
    """True if shoulders / upper torso look reliably visible (face may be off-screen or turned away)."""
    if pose_landmarks is None:
        return False
    lm = pose_landmarks.landmark
    ls, rs = lm[11], lm[12]  # shoulders
    le, re = lm[13], lm[14]  # elbows
    lh, rh = lm[23], lm[24]  # hips
    if ls.visibility >= min_vis and rs.visibility >= min_vis:
        return True
    if max(ls.visibility, rs.visibility) >= 0.55 and max(
        le.visibility, re.visibility, lh.visibility, rh.visibility
    ) >= 0.28:
        return True
    return False


def _detection_frame(frame: Any, max_width: int) -> Any:
    """Resize BGR ``frame`` so width ≤ ``max_width`` (aspect ratio kept). ``max_width`` ≤ 0 = original."""
    if max_width <= 0:
        return frame
    import cv2

    h, w = frame.shape[:2]
    if w <= max_width:
        return frame
    new_w = max_width
    new_h = max(1, int(round(h * (new_w / float(w)))))
    return cv2.resize(frame, (new_w, new_h), interpolation=cv2.INTER_AREA)


def analyze_face_segments(
    video_path: str,
    *,
    buffer_sec: float = 0.5,
    frame_stride: int = 5,
    min_detection_con: float = 0.5,
    model_selection: int = 1,
    detect_max_width: int = 0,
    include_body_without_face: bool = False,
    body_after_no_face_sec: Optional[float] = None,
    log: LogCb = None,
    progress: ProgressCb = None,
) -> Tuple[List[Tuple[float, float]], Dict[str, Any]]:
    """Return ``(segments, meta)`` where segments are ``(start_sec, end_sec)`` kept ranges.

    ``include_body_without_face``: also use MediaPipe Pose when no face is seen; upper body may
    extend a shot only after ``body_after_no_face_sec`` without a face (default scales with
    ``buffer_sec``). Face vs body stretches split into separate segments for Resolve clips.
    """
    dmw = max(0, int(detect_max_width))
    use_body = bool(include_body_without_face)

    _quiet_mediapipe_native_logs()
    with _stderr_to_devnull():
        try:
            import mediapipe as mp
        except ImportError as e:
            raise ImportError(
                "mediapipe is required. Run install.bat or: pip install -r requirements.txt"
            ) from e
        try:
            _ = mp.solutions  # type: ignore[attr-defined]
        except Exception as exc:
            raise ImportError(
                "mediapipe has no usable 'solutions' API (0.10.30+ dropped it for cvzone). "
                'Run: pip install "mediapipe>=0.10.9,<0.10.30"'
            ) from exc

        try:
            from cvzone.FaceDetectionModule import FaceDetector
        except ImportError as e:  # pragma: no cover - runtime env
            raise ImportError(
                "cvzone is required. Run install.bat or: pip install -r requirements.txt"
            ) from e

        ms = 1 if int(model_selection) != 0 else 0
        try:
            detector = FaceDetector(
                minDetectionCon=float(min_detection_con),
                modelSelection=ms,
            )
        except AttributeError as e:
            if "solutions" in str(e):
                raise ImportError(
                    "mediapipe is too new for cvzone (no mp.solutions). "
                    'Run: pip install "mediapipe>=0.10.9,<0.10.30"'
                ) from e
            raise

    if not os.path.isfile(video_path):
        raise FileNotFoundError(video_path)

    import cv2
    cap = cv2.VideoCapture(video_path)
    if not cap.isOpened():
        raise RuntimeError(f"Could not open video: {video_path}")

    fps = float(cap.get(cv2.CAP_PROP_FPS) or 0.0)
    if fps <= 0:
        cap.release()
        raise RuntimeError("Could not read FPS from video.")

    src_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0)
    src_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0)
    total_frames = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
    stride = max(1, int(frame_stride))
    buffer_sec = max(0.0, float(buffer_sec))
    if body_after_no_face_sec is None:
        body_gate_sec = _default_body_after_no_face_sec(buffer_sec)
    else:
        body_gate_sec = max(0.05, float(body_after_no_face_sec))

    segments: List[Tuple[float, float]] = []
    is_face_present = False
    seg_kind: str = "none"
    start_time = 0.0
    frame_count = 0
    last_seen_time = 0.0
    last_face_seen_time = -1e9

    cap_note = ""
    if dmw > 0 and src_w > dmw:
        cap_note = f", max width {dmw}px for detection"
    if use_body:
        cap_note = f"{cap_note}, face + body (body after {body_gate_sec:.1f}s no face)"
    pose = None
    if use_body:
        mp_pose = mp.solutions.pose
        with _stderr_to_devnull():
            pose = mp_pose.Pose(
                static_image_mode=True,
                model_complexity=0,
                smooth_landmarks=False,
                enable_segmentation=False,
                min_detection_confidence=0.5,
                min_tracking_confidence=0.5,
            )
    _log(
        log,
        f"Opened {os.path.basename(video_path)} — ~{src_w}×{src_h} px, {fps:.1f} fps, "
        f"every {stride} frame(s), gap {buffer_sec}s, {'far' if ms else 'near'} faces"
        f"{cap_note}",
    )

    try:
        while cap.isOpened():
            ret, frame = cap.read()
            if not ret:
                break

            if frame_count % stride == 0:
                current_time = frame_count / fps
                det_in = _detection_frame(frame, dmw)
                if frame_count == 0:
                    with _stderr_to_devnull():
                        _, bboxs = detector.findFaces(det_in, draw=False)
                else:
                    _, bboxs = detector.findFaces(det_in, draw=False)
                found_face = len(bboxs) > 0
                found_body = False
                if not found_face and pose is not None:
                    rgb = cv2.cvtColor(det_in, cv2.COLOR_BGR2RGB)
                    if frame_count == 0:
                        with _stderr_to_devnull():
                            pr = pose.process(rgb)
                    else:
                        pr = pose.process(rgb)
                    found_body = _upper_body_visible_from_pose(
                        pr.pose_landmarks if pr else None
                    )
                if found_face:
                    last_face_seen_time = current_time

                if found_face:
                    found_now = True
                elif use_body and found_body and (current_time - last_face_seen_time) >= body_gate_sec:
                    found_now = True
                else:
                    found_now = False

                if found_now:
                    kind = "face" if found_face else "body"
                    if not is_face_present:
                        start_time = current_time
                        is_face_present = True
                        seg_kind = kind
                        last_seen_time = current_time
                    elif use_body and kind != seg_kind and current_time > start_time + 1e-6:
                        segments.append((start_time, current_time))
                        start_time = current_time
                        seg_kind = kind
                        last_seen_time = current_time
                    else:
                        last_seen_time = current_time
                elif is_face_present:
                    if (current_time - last_seen_time) > buffer_sec:
                        segments.append((start_time, last_seen_time))
                        is_face_present = False
                        seg_kind = "none"

                if progress and (frame_count % (stride * 25) == 0 or frame_count == 0):
                    progress(frame_count, max(1, total_frames), current_time)

            frame_count += 1

        if is_face_present:
            end_t = (frame_count - 1) / fps if frame_count > 0 else 0.0
            segments.append((start_time, max(last_seen_time, end_t)))
    finally:
        cap.release()
        if pose is not None:
            pose.close()

    meta: Dict[str, Any] = {
        "analysis_fps": float(fps),
        "source_width": src_w,
        "source_height": src_h,
        "decoded_frames": int(frame_count),
        "detect_max_width": dmw,
        "include_body_without_face": use_body,
        "body_after_no_face_sec": body_gate_sec if use_body else None,
    }
    nseg = len(segments)
    _log(
        log,
        f"Done — {nseg} scene(s), scanned {frame_count} frame(s).",
    )
    return segments, meta
