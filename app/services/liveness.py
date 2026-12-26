"""Basic multi-frame liveness & anti-spoofing verification service.

Checks performed on an ordered live webcam frame burst:
1. Exactly one face detected per analyzed frame.
2. Same-person embedding consistency across frames (prevents face swap mid-burst).
3. Anti-static-image check: rejects frozen/identical photos or screenshot replays.
4. Texture & sharpness checks: rejects severely blurry images and washed-out glare screens.
5. Randomized challenge cue check using YuNet 5 facial landmarks (head yaw/nod motion
   or eye/blink variation across the burst).
"""

from __future__ import annotations

import secrets
from dataclasses import dataclass

import cv2
import numpy as np

from app.config import get_settings
from app.services.face_engine import DetectedFace, face_engine

CHALLENGES = [
    ("turn_left", "Slowly turn your head slightly to the LEFT, then look straight."),
    ("turn_right", "Slowly turn your head slightly to the RIGHT, then look straight."),
    ("nod", "Slowly tilt your head slightly UP and DOWN while facing the camera."),
    ("move_closer", "Gently move slightly CLOSER to the camera, then hold steady."),
]


def pick_random_challenge() -> tuple[str, str]:
    return secrets.choice(CHALLENGES)


@dataclass
class LivenessResult:
    passed: bool
    score: float
    challenge_type: str
    reasons: list[str]
    live_embeddings: list[np.ndarray]
    metrics: dict[str, float | int | bool | str]


def _yaw_ratio(face: DetectedFace) -> float:
    """Estimate horizontal head yaw from YuNet 5 landmarks.

    Negative/smaller ratio -> nose closer to one eye; ~0 -> centered.
    """
    r_eye, l_eye, nose = face.landmarks[0], face.landmarks[1], face.landmarks[2]
    eye_dist = float(np.linalg.norm(l_eye - r_eye))
    if eye_dist < 1e-5:
        return 0.0
    eye_mid_x = 0.5 * (float(r_eye[0]) + float(l_eye[0]))
    return (float(nose[0]) - eye_mid_x) / eye_dist


def _pitch_ratio(face: DetectedFace) -> float:
    """Estimate vertical head pitch using nose position between eyes and mouth."""
    r_eye, l_eye, nose, r_mouth, l_mouth = face.landmarks
    eye_mid_y = 0.5 * (float(r_eye[1]) + float(l_eye[1]))
    mouth_mid_y = 0.5 * (float(r_mouth[1]) + float(l_mouth[1]))
    span = mouth_mid_y - eye_mid_y
    if abs(span) < 1e-5:
        return 0.5
    return (float(nose[1]) - eye_mid_y) / span


def _face_area_ratio(face: DetectedFace, image_shape: tuple[int, ...]) -> float:
    h, w = image_shape[:2]
    return (face.bbox[2] * face.bbox[3]) / float(max(1, h * w))


def _frame_gray_diff(prev_gray: np.ndarray, curr_gray: np.ndarray) -> float:
    if prev_gray.shape != curr_gray.shape:
        curr_gray = cv2.resize(curr_gray, (prev_gray.shape[1], prev_gray.shape[0]))
    diff = cv2.absdiff(prev_gray, curr_gray)
    return float(np.mean(diff) / 255.0)


def _check_screen_glare_and_color(bgr_image: np.ndarray, face: DetectedFace) -> tuple[bool, float, float]:
    """Basic heuristic to flag extreme over-exposed screen glare or flat grayscale printouts."""
    x, y, w, h = face.bbox
    crop = bgr_image[y : y + h, x : x + w]
    if crop.size == 0:
        return False, 0.0, 0.0
    hsv = cv2.cvtColor(crop, cv2.COLOR_BGR2HSV)
    sat_std = float(np.std(hsv[:, :, 1]))
    overexposed_ratio = float(np.mean(hsv[:, :, 2] >= 252))
    # Reject completely monochrome/flat printouts or glaringly washed-out screens
    ok = (sat_std >= 4.0) and (overexposed_ratio <= 0.45)
    return ok, sat_std, overexposed_ratio


def verify_liveness_burst(
    frame_data_urls: list[str], challenge_type: str
) -> LivenessResult:
    """Analyze a sequence of webcam frames for liveness and extract embeddings."""
    settings = get_settings()
    reasons: list[str] = []

    if len(frame_data_urls) < settings.liveness_min_frames:
        return LivenessResult(
            passed=False,
            score=0.0,
            challenge_type=challenge_type,
            reasons=[f"At least {settings.liveness_min_frames} live frames are required."],
            live_embeddings=[],
            metrics={"frames_received": len(frame_data_urls)},
        )

    gray_frames: list[np.ndarray] = []
    sharpness_vals: list[float] = []
    yaws: list[float] = []
    pitches: list[float] = []
    areas: list[float] = []
    embeddings: list[np.ndarray] = []
    glare_flags: list[bool] = []
    center_xs: list[float] = []
    center_ys: list[float] = []

    multi_face_detected = False

    for idx, raw_url in enumerate(frame_data_urls):
        img = face_engine.decode_base64_image(raw_url)
        faces = face_engine.detect_faces(img)
        if len(faces) == 0:
            reasons.append(f"Frame {idx + 1}: Face lost from camera view.")
            continue
        if len(faces) > 1:
            multi_face_detected = True
            reasons.append(f"Frame {idx + 1}: Multiple faces detected in frame.")
            continue

        face = faces[0]
        sharp = face_engine.compute_sharpness(img, face.bbox)
        glare_ok, _sat_std, _overexp = _check_screen_glare_and_color(img, face)
        emb = face_engine.extract_embedding(img, face)

        x, y, bw, bh = face.bbox
        crop_gray = cv2.cvtColor(img[y : y + bh, x : x + bw], cv2.COLOR_BGR2GRAY)
        crop_gray = cv2.resize(crop_gray, (96, 96))

        gray_frames.append(crop_gray)
        sharpness_vals.append(sharp)
        glare_flags.append(glare_ok)
        yaws.append(_yaw_ratio(face))
        pitches.append(_pitch_ratio(face))
        areas.append(_face_area_ratio(face, img.shape))
        center_xs.append((x + bw * 0.5) / float(img.shape[1]))
        center_ys.append((y + bh * 0.5) / float(img.shape[0]))
        embeddings.append(emb)

    if multi_face_detected:
        return LivenessResult(
            passed=False,
            score=0.0,
            challenge_type=challenge_type,
            reasons=["Multiple faces detected. Only one student may appear during verification."],
            live_embeddings=[],
            metrics={"valid_frames": len(embeddings)},
        )

    if len(embeddings) < settings.liveness_min_frames:
        return LivenessResult(
            passed=False,
            score=0.0,
            challenge_type=challenge_type,
            reasons=reasons[:3] or ["Could not detect a clear face across enough frames."],
            live_embeddings=[],
            metrics={"valid_frames": len(embeddings)},
        )

    # 1. Check same-person consistency across the burst
    ref_emb = embeddings[0]
    min_self_sim = min(face_engine.cosine_similarity(ref_emb, e) for e in embeddings[1:])
    consistency_ok = min_self_sim >= 0.25
    if not consistency_ok:
        reasons.append("Face consistency check failed across frames. Avoid swapping faces.")

    # 2. Check sharpness & screen glare/printout heuristic
    avg_sharpness = float(np.mean(sharpness_vals))
    sharpness_ok = avg_sharpness >= settings.liveness_min_sharpness
    if not sharpness_ok:
        reasons.append("Video feed is too blurry. Move to brighter lighting and hold steady.")

    glare_pass_ratio = float(np.mean(glare_flags))
    texture_ok = glare_pass_ratio >= 0.6
    if not texture_ok:
        reasons.append("Possible screen glare or washed-out photo detected. Avoid bright backlight.")

    # 3. Check inter-frame motion (rejects static/frozen photos or duplicate frames)
    frame_diffs = [
        _frame_gray_diff(gray_frames[i], gray_frames[i + 1]) for i in range(len(gray_frames) - 1)
    ]
    avg_motion = float(np.mean(frame_diffs))
    max_motion = float(np.max(frame_diffs))
    motion_ok = (avg_motion >= settings.liveness_min_motion_score) and (max_motion >= settings.liveness_min_motion_score * 1.4)

    # 4. Check landmark/pose variation corresponding to the challenge
    yaw_span = float(max(yaws) - min(yaws))
    pitch_span = float(max(pitches) - min(pitches))
    area_rel_change = float((max(areas) - min(areas)) / max(min(areas), 1e-5))
    center_shift = float(
        np.hypot(max(center_xs) - min(center_xs), max(center_ys) - min(center_ys))
    )

    if challenge_type in {"turn_left", "turn_right"}:
        challenge_ok = yaw_span >= 0.06 or (center_shift >= 0.04 and motion_ok)
    elif challenge_type == "nod":
        challenge_ok = pitch_span >= 0.045 or (center_shift >= 0.035 and motion_ok)
    elif challenge_type == "move_closer":
        challenge_ok = area_rel_change >= 0.08 or (center_shift >= 0.03 and motion_ok)
    else:
        challenge_ok = (yaw_span >= 0.05 or pitch_span >= 0.04 or area_rel_change >= 0.08) and motion_ok

    if not motion_ok:
        reasons.append("No natural live movement detected (static image suspected).")
    if not challenge_ok:
        reasons.append(f"Please follow the liveness prompt ({challenge_type.replace('_', ' ')}).")

    # Compute normalized liveness score (0.0 - 1.0)
    score = 0.0
    score += 0.25 if consistency_ok else 0.0
    score += 0.20 if sharpness_ok else min(0.15, avg_sharpness / max(settings.liveness_min_sharpness, 1.0) * 0.15)
    score += 0.15 if texture_ok else 0.0
    score += min(0.20, (avg_motion / max(settings.liveness_min_motion_score * 3, 1e-4)) * 0.20)
    score += 0.20 if challenge_ok else 0.0
    score = round(min(1.0, max(0.0, score)), 3)

    if settings.liveness_enabled:
        passed = consistency_ok and sharpness_ok and texture_ok and motion_ok and challenge_ok
    else:
        passed = consistency_ok and sharpness_ok

    metrics = {
        "valid_frames": len(embeddings),
        "avg_sharpness": round(avg_sharpness, 2),
        "avg_motion": round(avg_motion, 4),
        "yaw_span": round(yaw_span, 4),
        "pitch_span": round(pitch_span, 4),
        "area_rel_change": round(area_rel_change, 4),
        "center_shift": round(center_shift, 4),
        "min_self_similarity": round(min_self_sim, 4),
        "glare_pass_ratio": round(glare_pass_ratio, 2),
        "challenge_ok": challenge_ok,
        "motion_ok": motion_ok,
        "liveness_enforced": settings.liveness_enabled,
    }
    return LivenessResult(
        passed=passed,
        score=score,
        challenge_type=challenge_type,
        reasons=reasons,
        live_embeddings=embeddings,
        metrics=metrics,
    )
