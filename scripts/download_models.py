"""Download official pretrained OpenCV Zoo ONNX models for YuNet & SFace.

Models downloaded:
1. face_detection_yunet_2023mar.onnx (~230 KB) - YuNet face detector + 5 landmarks
2. face_recognition_sface_2021dec.onnx (~38 MB) - SFace 128-D face recognition model

Source: https://github.com/opencv/opencv_zoo
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import requests

MODEL_URLS = {
    "face_detection_yunet_2023mar.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/"
        "face_detection_yunet/face_detection_yunet_2023mar.onnx"
    ),
    "face_recognition_sface_2021dec.onnx": (
        "https://github.com/opencv/opencv_zoo/raw/main/models/"
        "face_recognition_sface/face_recognition_sface_2021dec.onnx"
    ),
}

# Minimum expected file sizes (bytes) to guard against truncated / HTML error responses
MODEL_MIN_SIZES = {
    "face_detection_yunet_2023mar.onnx": 150_000,
    "face_recognition_sface_2021dec.onnx": 30_000_000,
}


def download_file(url: str, dest: Path, min_size: int) -> None:
    tmp_path = dest.with_suffix(dest.suffix + ".part")
    print(f"[models] Downloading {dest.name} ...")
    with requests.get(url, stream=True, timeout=120, allow_redirects=True) as resp:
        resp.raise_for_status()
        total = int(resp.headers.get("content-length", 0))
        downloaded = 0
        with open(tmp_path, "wb") as fh:
            for chunk in resp.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                fh.write(chunk)
                downloaded += len(chunk)
                if total > 0:
                    pct = downloaded * 100 / total
                    if downloaded == total or downloaded % (1024 * 1024 * 5) < 1024 * 256:
                        print(f"[models]   {dest.name}: {pct:.1f}% ({downloaded // 1024} KB)")
    size = tmp_path.stat().st_size
    if size < min_size:
        tmp_path.unlink(missing_ok=True)
        raise RuntimeError(
            f"Downloaded file {dest.name} is unexpectedly small ({size} bytes < {min_size})."
        )
    tmp_path.replace(dest)
    print(f"[models] Saved {dest} ({size // 1024} KB)")


def ensure_models(model_dir: str | Path | None = None) -> dict[str, bool]:
    target_dir = Path(model_dir or os.getenv("MODEL_DIR", "./models")).resolve()
    target_dir.mkdir(parents=True, exist_ok=True)
    status: dict[str, bool] = {}

    for filename, url in MODEL_URLS.items():
        dest = target_dir / filename
        min_size = MODEL_MIN_SIZES[filename]
        if dest.exists() and dest.stat().st_size >= min_size:
            status[filename] = True
            continue
        download_file(url, dest, min_size)
        status[filename] = dest.exists() and dest.stat().st_size >= min_size
    return status


if __name__ == "__main__":
    project_root = Path(__file__).resolve().parent.parent
    env_dir = os.getenv("MODEL_DIR")
    target = Path(env_dir) if env_dir else project_root / "models"
    try:
        results = ensure_models(target)
        print("[models] Ready:", results)
    except Exception as exc:
        print(f"[models] ERROR: {exc}", file=sys.stderr)
        sys.exit(1)
