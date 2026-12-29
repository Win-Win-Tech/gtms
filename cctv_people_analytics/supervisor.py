#!/usr/bin/env python3
"""Isolated Phase 1 supervisor: Camera-2 RTSP → H.264 → MediaMTX → browser preview."""

from __future__ import annotations

import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlparse

import config
from detector import PersonDetector
from redact import public_rtsp_label, redact_text

STATE_LOCK = threading.Lock()
STATE: dict[str, Any] = {
    "camera_name": config.CAMERA_NAME,
    "camera_endpoint": "",
    "connection_status": "starting",
    "stream_status": "starting",
    "playback": "webrtc_then_hls",
    "last_error": "",
    "ffmpeg_restarts": 0,
    "mediamtx_restarts": 0,
    "last_ok_at": None,
    "started_at": datetime.now(timezone.utc).isoformat(),
    "hls_url": "",
    "whep_url": "",
}

STOP = threading.Event()
CHILDREN: dict[str, subprocess.Popen] = {}
DETECTOR = PersonDetector()


def log(message: str) -> None:
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    print(f"{stamp} | {redact_text(message)}", flush=True)


def update_state(**kwargs: Any) -> None:
    with STATE_LOCK:
        STATE.update(kwargs)


def snapshot_state() -> dict[str, Any]:
    with STATE_LOCK:
        data = dict(STATE)
    data["hls_url"] = f"http://127.0.0.1:{config.MTX_HLS_PORT}/{config.STREAM_PATH}/index.m3u8"
    data["whep_url"] = f"http://127.0.0.1:{config.MTX_WEBRTC_PORT}/{config.STREAM_PATH}/whep"
    if not child_running("mediamtx") or not child_running("ffmpeg"):
        data["connection_status"] = "offline"
        data["stream_status"] = "offline"
        if not data.get("last_error"):
            data["last_error"] = "Camera stream process is not running"
    return data


def write_mediamtx_config() -> Path:
    config.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = config.RUNTIME_DIR / "mediamtx.yml"
    path.write_text(
        f"""api: yes
apiAddress: 127.0.0.1:{config.MTX_API_PORT}
hls: yes
hlsAddress: :{config.MTX_HLS_PORT}
hlsAllowOrigin: '*'
hlsVariant: lowLatency
webrtc: yes
webrtcAddress: :{config.MTX_WEBRTC_PORT}
webrtcAllowOrigin: '*'
webrtcAdditionalHosts: [127.0.0.1]
webrtcIPsFromInterfaces: yes
webrtcLocalUDPAddress: :{config.MTX_ICE_PORT}
rtsp: yes
rtspAddress: 127.0.0.1:{config.MTX_RTSP_PORT}
rtpAddress: :18002
rtcpAddress: :18003
rtmp: no
srt: no
pathDefaults:
  record: no
paths:
  {config.STREAM_PATH}:
    source: publisher
""",
        encoding="utf-8",
    )
    return path


def start_mediamtx() -> subprocess.Popen:
    cfg = write_mediamtx_config()
    if not config.MEDIAMTX_BIN.exists():
        raise FileNotFoundError(f"MediaMTX binary not found: {config.MEDIAMTX_BIN}")
    log_file = open(config.RUNTIME_DIR / "mediamtx.log", "ab")
    proc = subprocess.Popen(
        [str(config.MEDIAMTX_BIN), str(cfg)],
        cwd=str(config.RUNTIME_DIR),
        stdout=log_file,
        stderr=subprocess.STDOUT,
    )
    CHILDREN["mediamtx"] = proc
    log(f"MediaMTX started pid={proc.pid}")
    return proc


def ffmpeg_command() -> list[str]:
    publish_url = f"rtsp://127.0.0.1:{config.MTX_RTSP_PORT}/{config.STREAM_PATH}"
    return [
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "warning",
        "-rtsp_transport",
        "tcp",
        "-timeout",
        "10000000",
        "-i",
        config.RTSP_URL,
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-tune",
        "zerolatency",
        "-pix_fmt",
        "yuv420p",
        "-vf",
        f"scale={config.PREVIEW_WIDTH}:-2",
        "-r",
        str(min(config.PREVIEW_FPS, 10)),
        "-g",
        str(config.PREVIEW_FPS),
        "-f",
        "rtsp",
        "-rtsp_transport",
        "tcp",
        publish_url,
    ]


def start_ffmpeg() -> subprocess.Popen:
    err_path = config.RUNTIME_DIR / "ffmpeg.log"
    err_file = open(err_path, "ab")
    proc = subprocess.Popen(
        ffmpeg_command(),
        stdout=subprocess.DEVNULL,
        stderr=err_file,
    )
    CHILDREN["ffmpeg"] = proc
    log(f"FFmpeg publisher started pid={proc.pid}")
    return proc


def _http_get(url: str, timeout: float = 2.0) -> bytes:
    req = urllib.request.Request(url, method="GET")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read()


def mtx_path_ready() -> bool:
    url = f"http://127.0.0.1:{config.MTX_API_PORT}/v3/paths/get/{config.STREAM_PATH}"
    try:
        payload = json.loads(_http_get(url).decode("utf-8"))
        return bool(payload.get("ready") or payload.get("sourceReady") or payload.get("bytesReceived"))
    except Exception:
        return False


def hls_ready() -> bool:
    url = f"http://127.0.0.1:{config.MTX_HLS_PORT}/{config.STREAM_PATH}/index.m3u8"
    try:
        body = _http_get(url).decode("utf-8", errors="replace")
        return "#EXTM3U" in body
    except Exception:
        return False


def child_running(name: str) -> bool:
    proc = CHILDREN.get(name)
    return proc is not None and proc.poll() is None


def last_ffmpeg_error() -> str:
    path = config.RUNTIME_DIR / "ffmpeg.log"
    if not path.exists():
        return ""
    lines = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if "no version information available" in line:
            continue
        if line.strip():
            lines.append(line)
    return redact_text("\n".join(lines[-20:])).strip()


def stop_child(name: str) -> None:
    proc = CHILDREN.get(name)
    if proc is None or proc.poll() is not None:
        return
    proc.terminate()
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        proc.kill()


def monitor_loop() -> None:
    backoff = 2.0
    not_ready_since: float | None = None
    while not STOP.is_set():
        try:
            if not child_running("mediamtx"):
                update_state(connection_status="offline", stream_status="offline", last_error="MediaMTX is not running")
                log("MediaMTX is not running; restarting")
                stop_child("ffmpeg")
                start_mediamtx()
                with STATE_LOCK:
                    STATE["mediamtx_restarts"] += 1
                time.sleep(1)
                start_ffmpeg()
                with STATE_LOCK:
                    STATE["ffmpeg_restarts"] += 1
                not_ready_since = time.monotonic()
                time.sleep(backoff)
                backoff = min(backoff * 1.5, 15)
                continue

            if not child_running("ffmpeg"):
                err = last_ffmpeg_error() or "FFmpeg publisher stopped"
                update_state(connection_status="reconnecting", stream_status="offline", last_error=err)
                log(f"FFmpeg not running; reconnecting. {err[-240:]}")
                start_ffmpeg()
                with STATE_LOCK:
                    STATE["ffmpeg_restarts"] += 1
                not_ready_since = time.monotonic()
                time.sleep(backoff)
                backoff = min(backoff * 1.5, 15)
                continue

            if hls_ready() or mtx_path_ready():
                update_state(
                    connection_status="online",
                    stream_status="online",
                    last_error="",
                    last_ok_at=datetime.now(timezone.utc).isoformat(),
                )
                backoff = 2.0
                not_ready_since = None
            else:
                update_state(connection_status="connecting", stream_status="connecting")
                if not_ready_since is None:
                    not_ready_since = time.monotonic()
                elif time.monotonic() - not_ready_since >= 10:
                    log("Camera stream stayed unready; restarting publisher")
                    stop_child("ffmpeg")
                    not_ready_since = time.monotonic()
        except Exception as exc:
            update_state(connection_status="reconnecting", stream_status="offline", last_error=redact_text(str(exc)))
            log(f"Monitor recovered from error: {redact_text(str(exc))}")
            time.sleep(backoff)
        time.sleep(2)


def authorized(handler: BaseHTTPRequestHandler) -> bool:
    header = handler.headers.get("Authorization", "")
    token = ""
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
    if not token:
        query = parse_qs(urlparse(handler.path).query)
        token = (query.get("token") or [""])[0]
    return bool(config.PREVIEW_TOKEN) and token == config.PREVIEW_TOKEN


class PreviewHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        log("preview " + (fmt % args))

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlparse(self.path)
        if parsed.path in ("/", "/preview", "/index.html"):
            if not authorized(self):
                self._send(401, b"Unauthorized", "text/plain")
                return
            html = (config.ROOT / "preview" / "index.html").read_bytes()
            self._send(200, html, "text/html; charset=utf-8")
            return
        if parsed.path == "/api/status":
            if not authorized(self):
                self._send(401, b'{"error":"unauthorized"}', "application/json")
                return
            payload = json.dumps(snapshot_state()).encode("utf-8")
            self._send(200, payload, "application/json")
            return
        if parsed.path == "/api/detections":
            if not authorized(self):
                self._send(401, b'{"error":"unauthorized"}', "application/json")
                return
            payload = json.dumps(DETECTOR.snapshot()).encode("utf-8")
            self._send(200, payload, "application/json")
            return
        if parsed.path == "/api/overlay.mjpg":
            if not authorized(self):
                self._send(401, b"Unauthorized", "text/plain")
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while not STOP.is_set():
                    frame = DETECTOR.overlay_bytes()
                    if frame:
                        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n")
                        self.wfile.flush()
                    time.sleep(0.25)
            except (BrokenPipeError, ConnectionResetError):
                return
            return
        if parsed.path == "/api/health":
            payload = json.dumps({"ok": True, "service": "cctv_people_analytics"}).encode("utf-8")
            self._send(200, payload, "application/json")
            return
        self._send(404, b"Not found", "text/plain")


def acquire_lock() -> None:
    config.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    if config.LOCK_PATH.exists():
        try:
            old_pid = int(config.LOCK_PATH.read_text(encoding="utf-8").strip())
            os.kill(old_pid, 0)
            raise SystemExit(f"Phase 1 supervisor already running pid={old_pid}")
        except (ValueError, OSError, ProcessLookupError):
            pass
    config.LOCK_PATH.write_text(str(os.getpid()), encoding="utf-8")


def shutdown(*_args: Any) -> None:
    STOP.set()
    DETECTOR.stop.set()
    for name, proc in list(CHILDREN.items()):
        if proc.poll() is None:
            log(f"Stopping {name} pid={proc.pid}")
            proc.terminate()
    deadline = time.time() + 5
    for proc in CHILDREN.values():
        remaining = max(0.1, deadline - time.time())
        try:
            proc.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            proc.kill()
    if config.LOCK_PATH.exists():
        config.LOCK_PATH.unlink()


def main() -> None:
    if not config.RTSP_URL:
        raise SystemExit("CCTV_CAMERA2_RTSP_URL is not set")
    if not config.PREVIEW_TOKEN:
        raise SystemExit("CCTV_PREVIEW_TOKEN is not set")

    acquire_lock()
    update_state(camera_endpoint=public_rtsp_label(config.RTSP_URL))
    signal.signal(signal.SIGINT, shutdown)
    signal.signal(signal.SIGTERM, shutdown)

    start_mediamtx()
    time.sleep(1)
    start_ffmpeg()
    for _ in range(20):
        if hls_ready() or mtx_path_ready():
            break
        time.sleep(0.5)
    DETECTOR.start()

    monitor = threading.Thread(target=monitor_loop, name="phase1-monitor", daemon=True)
    monitor.start()

    server = ThreadingHTTPServer(("0.0.0.0", config.PREVIEW_PORT), PreviewHandler)
    log(f"Preview listening on http://127.0.0.1:{config.PREVIEW_PORT}/")
    try:
        server.serve_forever()
    finally:
        shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
