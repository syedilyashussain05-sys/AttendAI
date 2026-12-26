"""OpenCV YuNet Face Detection + SFace Pretrained Deep Face Recognition Engine.

Uses official OpenCV Zoo ONNX models:
- Detector: face_detection_yunet_2023mar.onnx (outputs bounding box + 5 facial landmarks)
- Recognizer: face_recognition_sface_2021dec.onnx (128-D L2-normalized embedding, cosine match)

All image frames are decoded and processed strictly in RAM — never saved to disk.
"""

from __future__ import annotations

import base64
import binascii
import logging
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import cv2
import numpy as np

from app.config import get_settings

logger = logging.getLogger(__name__)

YUNET_FILENAME = "face_detection_yunet_2023mar.onnx"
SFACE_FILENAME = "face_recognition_sface_2021dec.onnx"
MODEL_NAME = "sface_2021dec"
MAX_IMAGE_BYTES = 6 * 1024 * 1024  # 6 MB guard per base64 frame
MAX_FRAME_DIM = 960


@dataclass
class DetectedFace:
    bbox: tuple[int, int, int, int]  # (x, y, w, h)
    score: float
    # 5 landmarks from YuNet: right_eye, left_eye, nose_tip, right_mouth, left_mouth
    landmarks: np.ndarray  # shape (5, 2)
    raw_row: np.ndarray  # shape (15,) needed for SFace alignCrop


class FaceEngineError(RuntimeError):
    """Raised when face engine cannot process a request or models are unavailable."""


class FaceEngine:
    """Thread-safe singleton wrapper for YuNet detector and SFace recognizer."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._detector: Any | None = None
        self._recognizer: Any | None = None
        self._loaded = False
        self._last_error: str | None = None

    @property
    def model_dir(self) -> Path:
        return get_settings().model_dir

    @property
    def yunet_path(self) -> Path:
        return self.model_dir / YUNET_FILENAME

    @property
    def sface_path(self) -> Path:
        return self.model_dir / SFACE_FILENAME

    def get_status(self) -> dict[str, Any]:
        return {
            "loaded": self._loaded,
            "model_name": MODEL_NAME,
            "detector_present": self.yunet_path.exists(),
            "recognizer_present": self.sface_path.exists(),
            "match_threshold": get_settings().face_match_threshold,
            "error": self._last_error,
        }

    def load_models(self, allow_download: bool | None = None) -> bool:
        settings = get_settings()
        should_download = settings.auto_download_models if allow_download is None else allow_download

        with self._lock:
            if self._loaded and self._detector is not None and self._recognizer is not None:
                return True

            if (not self.yunet_path.exists() or not self.sface_path.exists()) and should_download:
                try:
                    from scripts.download_models import ensure_models

                    ensure_models(self.model_dir)
                except Exception as exc:
                    self._last_error = f"Model download failed: {exc}"
                    logger.warning(self._last_error)

            if not self.yunet_path.exists() or not self.sface_path.exists():
                self._last_error = (
                    "Pretrained ONNX face models are missing. "
                    "Run `python scripts/download_models.py` to fetch YuNet & SFace."
                )
                return False

            try:
                self._detector = cv2.FaceDetectorYN.create(
                    str(self.yunet_path),
                    "",
                    (320, 320),
                    score_threshold=settings.face_detection_score_threshold,
                    nms_threshold=0.3,
                    top_k=10,
                )
                self._recognizer = cv2.FaceRecognizerSF.create(str(self.sface_path), "")
                self._loaded = True
                self._last_error = None
                logger.info("Loaded OpenCV YuNet detector and SFace recognizer successfully.")
                return True
            except Exception as exc:
                self._loaded = False
                self._last_error = f"Failed to initialize OpenCV DNN face models: {exc}"
                logger.exception(self._last_error)
                return False

    def _ensure_ready(self) -> None:
        if not self._loaded:
            if not self.load_models():
                raise FaceEngineError(self._last_error or "Face recognition models are not available.")

    def decode_base64_image(self, data_url: str) -> np.ndarray:
        """Decode a base64 image (with or without data URL prefix) into an OpenCV BGR array."""
        if not data_url or not isinstance(data_url, str):
            raise FaceEngineError("Empty image payload received.")

        payload = data_url.strip()
        if "," in payload and payload.startswith("data:"):
            payload = payload.split(",", 1)[1]

        if len(payload) > MAX_IMAGE_BYTES * 2:
            raise FaceEngineError("Image frame exceeds maximum allowed size.")

        try:
            raw_bytes = base64.b64decode(payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise FaceEngineError("Invalid base64 image data.") from exc

        if len(raw_bytes) > MAX_IMAGE_BYTES or len(raw_bytes) < 256:
            raise FaceEngineError("Image frame size is invalid or corrupted.")

        arr = np.frombuffer(raw_bytes, dtype=np.uint8)
        image = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if image is None or image.size == 0:
            raise FaceEngineError("Could not decode image frame. Use JPEG or PNG.")

        h, w = image.shape[:2]
        if w < 120 or h < 120:
            raise FaceEngineError("Image resolution is too low for reliable face recognition.")

        max_side = max(h, w)
        if max_side > MAX_FRAME_DIM:
            scale = MAX_FRAME_DIM / float(max_side)
            image = cv2.resize(image, (int(w * scale), int(h * scale)), interpolation=cv2.INTER_AREA)

        return image

    def detect_faces(self, bgr_image: np.ndarray) -> list[DetectedFace]:
        """Detect faces and 5 facial landmarks using OpenCV YuNet."""
        self._ensure_ready()
        h, w = bgr_image.shape[:2]
        with self._lock:
            assert self._detector is not None
            self._detector.setInputSize((w, h))
            _, raw_faces = self._detector.detect(bgr_image)

        if raw_faces is None or len(raw_faces) == 0:
            return []

        faces: list[DetectedFace] = []
        for row in raw_faces:
            x, y, bw, bh = [int(round(v)) for v in row[:4]]
            # Clamp box within image bounds
            x = max(0, x)
            y = max(0, y)
            bw = max(1, min(bw, w - x))
            bh = max(1, min(bh, h - y))
            landmarks = np.array(
                [
                    [row[4], row[5]],    # right eye (image-left from viewer's perspective)
                    [row[6], row[7]],    # left eye
                    [row[8], row[9]],    # nose tip
                    [row[10], row[11]],  # right mouth corner
                    [row[12], row[13]],  # left mouth corner
                ],
                dtype=np.float32,
            )
            score = float(row[14])
            faces.append(DetectedFace(bbox=(x, y, bw, bh), score=score, landmarks=landmarks, raw_row=row.copy()))

        # Sort largest face first
        faces.sort(key=lambda f: f.bbox[2] * f.bbox[3], reverse=True)
        return faces

    def compute_sharpness(self, bgr_image: np.ndarray, bbox: tuple[int, int, int, int]) -> float:
        x, y, w, h = bbox
        crop = bgr_image[y : y + h, x : x + w]
        if crop.size == 0:
            return 0.0
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        return float(cv2.Laplacian(gray, cv2.CV_64F).var())

    def extract_embedding(self, bgr_image: np.ndarray, face: DetectedFace) -> np.ndarray:
        """Align face using 5 landmarks and extract L2-normalized 128-D SFace embedding."""
        self._ensure_ready()
        with self._lock:
            assert self._recognizer is not None
            aligned = self._recognizer.alignCrop(bgr_image, face.raw_row)
            feat = self._recognizer.feature(aligned)

        vec = np.asarray(feat, dtype=np.float32).reshape(-1)
        norm = float(np.linalg.norm(vec))
        if norm < 1e-8:
            raise FaceEngineError("Failed to extract valid facial feature vector.")
        return vec / norm

    @staticmethod
    def cosine_similarity(emb_a: np.ndarray | list[float], emb_b: np.ndarray | list[float]) -> float:
        a = np.asarray(emb_a, dtype=np.float32).reshape(-1)
        b = np.asarray(emb_b, dtype=np.float32).reshape(-1)
        denom = float(np.linalg.norm(a) * np.linalg.norm(b))
        if denom < 1e-8:
            return 0.0
        return float(np.dot(a, b) / denom)

    def build_enrollment_template(
        self, frame_data_urls: list[str], min_samples: int
    ) -> tuple[list[float], list[list[float]], dict[str, Any]]:
        """Validate enrollment frames, enforce single face consistency, and return centroid + samples."""
        self._ensure_ready()
        settings = get_settings()

        embeddings: list[np.ndarray] = []
        sharpness_scores: list[float] = []
        rejected_reasons: list[str] = []

        for idx, raw_url in enumerate(frame_data_urls):
            img = self.decode_base64_image(raw_url)
            faces = self.detect_faces(img)
            if len(faces) == 0:
                rejected_reasons.append(f"Frame {idx + 1}: No face detected.")
                continue
            if len(faces) > 1:
                rejected_reasons.append(f"Frame {idx + 1}: Multiple faces detected. Stay alone in frame.")
                continue

            face = faces[0]
            h, w = img.shape[:2]
            face_ratio = (face.bbox[2] * face.bbox[3]) / float(h * w)
            if face_ratio < 0.035:
                rejected_reasons.append(f"Frame {idx + 1}: Move closer to the camera.")
                continue

            sharpness = self.compute_sharpness(img, face.bbox)
            if sharpness < settings.liveness_min_sharpness * 0.8:
                rejected_reasons.append(f"Frame {idx + 1}: Image too blurry ({sharpness:.1f}). Hold steady.")
                continue

            emb = self.extract_embedding(img, face)
            embeddings.append(emb)
            sharpness_scores.append(sharpness)

        if len(embeddings) < min_samples:
            detail = " ".join(rejected_reasons[:3]) or "Insufficient clear face samples."
            raise FaceEngineError(
                f"Need at least {min_samples} clear single-face photos, got {len(embeddings)}. {detail}"
            )

        # Ensure all enrollment photos belong to the same person
        ref = embeddings[0]
        for idx, emb in enumerate(embeddings[1:], start=2):
            sim = self.cosine_similarity(ref, emb)
            if sim < 0.30:
                raise FaceEngineError(
                    f"Enrollment photos appear inconsistent (frame {idx} similarity {sim:.2f}). "
                    "Please ensure only your own face is captured in good lighting."
                )

        centroid = np.mean(np.stack(embeddings, axis=0), axis=0)
        centroid = centroid / max(float(np.linalg.norm(centroid)), 1e-8)

        stats = {
            "accepted_samples": len(embeddings),
            "rejected_count": len(rejected_reasons),
            "avg_sharpness": round(float(np.mean(sharpness_scores)), 2),
            "model_name": MODEL_NAME,
            "embedding_dim": int(centroid.shape[0]),
        }
        return (
            [round(float(x), 6) for x in centroid.tolist()],
            [[round(float(x), 6) for x in emb.tolist()] for emb in embeddings],
            stats,
        )

    def match_embeddings(
        self,
        live_embeddings: list[np.ndarray],
        stored_centroid: list[float],
        stored_samples: list[list[float]],
        threshold: float | None = None,
    ) -> tuple[bool, float, dict[str, Any]]:
        """Compare live verification burst embeddings against student's decrypted template."""
        if not live_embeddings:
            return False, 0.0, {"reason": "No live face embeddings available."}

        match_threshold = threshold if threshold is not None else get_settings().face_match_threshold
        centroid_vec = np.asarray(stored_centroid, dtype=np.float32)

        centroid_scores = [self.cosine_similarity(e, centroid_vec) for e in live_embeddings]
        sample_max_scores: list[float] = []
        for e in live_embeddings:
            if stored_samples:
                sample_max_scores.append(max(self.cosine_similarity(e, s) for s in stored_samples))
            else:
                sample_max_scores.append(self.cosine_similarity(e, centroid_vec))

        best_centroid = max(centroid_scores)
        median_centroid = float(np.median(centroid_scores))
        best_sample = max(sample_max_scores)

        # Robust composite score: relies strongly on median centroid (resists single-frame flukes)
        combined_score = float(0.50 * median_centroid + 0.30 * best_centroid + 0.20 * best_sample)
        matched = (combined_score >= match_threshold) and (best_centroid >= match_threshold - 0.03)

        details = {
            "combined_score": round(combined_score, 4),
            "median_centroid_score": round(median_centroid, 4),
            "best_centroid_score": round(best_centroid, 4),
            "best_sample_score": round(best_sample, 4),
            "threshold": match_threshold,
            "frames_matched": sum(1 for s in centroid_scores if s >= match_threshold - 0.02),
            "total_frames": len(live_embeddings),
        }
        return matched, round(combined_score, 4), details


face_engine = FaceEngine()
