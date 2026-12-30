"""Load isolated Camera-2 settings from environment / .env."""

from __future__ import annotations

import os
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parent
ENV_PATH = ROOT / ".env"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ENV_PATH)


def _int(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, default))
    except (TypeError, ValueError):
        return default


CAMERA_NAME = os.environ.get("CCTV_CAMERA2_NAME", "Camera-2")
RTSP_URL = os.environ.get("CCTV_CAMERA2_RTSP_URL", "").strip()
PREVIEW_TOKEN = os.environ.get("CCTV_PREVIEW_TOKEN", "").strip()

MTX_RTSP_PORT = _int("CCTV_MTX_RTSP_PORT", 18554)
MTX_HLS_PORT = _int("CCTV_MTX_HLS_PORT", 18888)
MTX_WEBRTC_PORT = _int("CCTV_MTX_WEBRTC_PORT", 18889)
MTX_API_PORT = _int("CCTV_MTX_API_PORT", 19997)
MTX_ICE_PORT = _int("CCTV_MTX_ICE_PORT", 18189)
PREVIEW_PORT = _int("CCTV_PREVIEW_PORT", 18080)

PREVIEW_WIDTH = _int("CCTV_PREVIEW_WIDTH", 1280)
PREVIEW_FPS = _int("CCTV_PREVIEW_FPS", 15)

DETECT_MODEL = os.environ.get("CCTV_DETECT_MODEL", "yolov8n.onnx").strip() or "yolov8n.onnx"
MIN_DETECT_CONFIDENCE = 0.75


def _confidence(name: str, default: float) -> float:
    try:
        value = float(os.environ.get(name, default))
    except (TypeError, ValueError):
        value = default
    return max(MIN_DETECT_CONFIDENCE, value)


DETECT_CONFIDENCE = _confidence("CCTV_DETECT_CONFIDENCE", MIN_DETECT_CONFIDENCE)
DETECT_FPS = _int("CCTV_DETECT_FPS", 3)
DETECT_IMGSZ = _int("CCTV_DETECT_IMGSZ", 640)
DETECT_THREADS = _int("CCTV_DETECT_THREADS", 2)

STREAM_PATH = "camera-2"
RUNTIME_DIR = ROOT / "runtime"
LOCK_PATH = RUNTIME_DIR / "phase1.lock"


def _mediamtx_bin() -> Path:
    configured = os.environ.get("CCTV_MEDIAMTX_BIN", "").strip()
    candidates = []
    if configured:
        candidates.append(Path(configured))
    default = ROOT.parent / "patrol_backend" / "bin" / "mediamtx" / "mediamtx"
    candidates.extend([default, default.with_suffix(".exe")])
    for candidate in candidates:
        if candidate.exists():
            return candidate
        exe = candidate.with_suffix(".exe")
        if exe.exists():
            return exe
    return Path(configured) if configured else default


MEDIAMTX_BIN = _mediamtx_bin()


def _ffmpeg_bin() -> str:
    configured = os.environ.get("CCTV_FFMPEG_BIN", "").strip()
    if configured and Path(configured).exists():
        return configured
    found = shutil.which("ffmpeg")
    if found:
        return found
    candidates = []
    if os.name == "nt":
        local = os.environ.get("LOCALAPPDATA", "")
        candidates.extend(
            [
                Path(local) / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe",
                Path(r"C:\ffmpeg\bin\ffmpeg.exe"),
                Path(r"C:\Program Files\ffmpeg\bin\ffmpeg.exe"),
                Path(r"C:\ProgramData\chocolatey\bin\ffmpeg.exe"),
                Path.home() / "scoop" / "shims" / "ffmpeg.exe",
            ]
        )
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    if os.name == "nt":
        winget = Path(os.environ.get("LOCALAPPDATA", "")) / "Microsoft" / "WinGet" / "Packages"
        if winget.exists():
            matches = sorted(winget.glob("**/ffmpeg.exe"))
            if matches:
                return str(matches[-1])
    return configured or "ffmpeg"


FFMPEG_BIN = _ffmpeg_bin()
