"""Named detection profiles → buffer, stride, confidence, MediaPipe model range (cvzone).

Optional keys ``include_body_without_face`` and ``body_after_no_face_sec`` are applied only
when present so older presets leave the body checkbox / field unchanged.
"""

from __future__ import annotations

from typing import NotRequired, Optional, TypedDict


class DetectionPreset(TypedDict):
    buffer_sec: float
    frame_stride: int
    min_detection_con: float
    model_selection: int  # 0 = short range (~2 m), 1 = full range (~5 m), see cvzone FaceDetector
    include_body_without_face: NotRequired[bool]
    body_after_no_face_sec: NotRequired[Optional[float]]  # None = empty field → auto from buffer


# Tuned for face-in-shot workflows; user can still edit numbers after applying a preset.
PRESETS: dict[str, DetectionPreset] = {
    "balanced": {
        "buffer_sec": 0.5,
        "frame_stride": 5,
        "min_detection_con": 0.5,
        "model_selection": 1,
    },
    "closeup_head": {
        "buffer_sec": 0.4,
        "frame_stride": 3,
        "min_detection_con": 0.55,
        "model_selection": 0,
    },
    "varied_shots": {
        "buffer_sec": 1.0,
        "frame_stride": 4,
        "min_detection_con": 0.4,
        "model_selection": 1,
    },
    "fast_cuts": {
        "buffer_sec": 0.22,
        "frame_stride": 3,
        "min_detection_con": 0.45,
        "model_selection": 1,
    },
    "draft_speed": {
        "buffer_sec": 0.55,
        "frame_stride": 10,
        "min_detection_con": 0.48,
        "model_selection": 1,
    },
    # --- Scenario-oriented (often toggles Faces + upper body + body delay)
    "sparse_distant_faces": {
        "buffer_sec": 1.15,
        "frame_stride": 5,
        "min_detection_con": 0.4,
        "model_selection": 1,
        "include_body_without_face": True,
        "body_after_no_face_sec": None,
    },
    "crowded_many_faces": {
        "buffer_sec": 0.34,
        "frame_stride": 3,
        "min_detection_con": 0.55,
        "model_selection": 1,
        "include_body_without_face": False,
    },
    "long_faces_then_wide": {
        # Talking heads then long wide / OTS without face — body picks up after a short beat
        "buffer_sec": 0.95,
        "frame_stride": 4,
        "min_detection_con": 0.44,
        "model_selection": 1,
        "include_body_without_face": True,
        "body_after_no_face_sec": 0.75,
    },
    "slow_arthouse": {
        "buffer_sec": 1.4,
        "frame_stride": 7,
        "min_detection_con": 0.4,
        "model_selection": 1,
        "include_body_without_face": True,
        "body_after_no_face_sec": None,
    },
    "heavy_b_roll": {
        # Cutaways, landscapes, backs to camera — few faces, body helps when someone is in frame
        "buffer_sec": 1.65,
        "frame_stride": 6,
        "min_detection_con": 0.38,
        "model_selection": 1,
        "include_body_without_face": True,
        "body_after_no_face_sec": 0.5,
    },
}

PRESET_ORDER: tuple[str, ...] = (
    "balanced",
    "closeup_head",
    "varied_shots",
    "fast_cuts",
    "draft_speed",
    "sparse_distant_faces",
    "crowded_many_faces",
    "long_faces_then_wide",
    "slow_arthouse",
    "heavy_b_roll",
)


def normalize_preset_id(preset_id: str | None) -> str:
    pid = (preset_id or "").strip()
    return pid if pid in PRESETS else "balanced"
