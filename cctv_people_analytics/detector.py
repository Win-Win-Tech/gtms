"""Phase 2 person detector. Reads the isolated local stream, not the camera URL."""

from __future__ import annotations

import socket
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

import cv2
import numpy as np

import config
from attributes import AgeGenderEstimator
from counter import DailyPeopleCounter
from tracker import IouTracker

IST = ZoneInfo("Asia/Kolkata")
PERSON_CLASS_ID = 0


class PersonDetector:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.tracker = IouTracker()
        self.counter = DailyPeopleCounter(config.RUNTIME_DIR / "daily_count.json")
        self.tracker.next_id = self.counter.next_id
        self.attributes = AgeGenderEstimator()
        self.model = None
        self.latest_frame: np.ndarray | None = None
        self.last_frame_at = 0.0
        self.frame_lock = threading.Lock()
        self.ffmpeg_proc: subprocess.Popen | None = None
        self.latest: dict[str, Any] = {
            "camera_name": config.CAMERA_NAME,
            "detector_status": "starting",
            "model": config.DETECT_MODEL,
            "confidence_threshold": config.DETECT_CONFIDENCE,
            "inference_fps_target": config.DETECT_FPS,
            "inference_fps": 0.0,
            "visible_people": 0,
            "people_count": self.counter.people_count,
            "count_date": self.counter.date,
            "detection_events": self.counter.people_count,
            "last_detection_at": None,
            "people": [],
            "last_error": "",
            "frame_width": int(config.PREVIEW_WIDTH),
            "frame_height": int(round(config.PREVIEW_WIDTH * 9 / 16)),
        }
        self.overlay_jpeg: bytes | None = None
        self._fps_window: list[float] = []
        self._last_tile_at = 0.0
        self._last_tile_people: list[dict] = []

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            data = dict(self.latest)
        data.update(self.counter.snapshot())
        data["detection_events"] = data["people_count"]
        return data

    def overlay_bytes(self) -> bytes | None:
        with self.lock:
            return self.overlay_jpeg

    def start(self) -> None:
        thread = threading.Thread(target=self._run, name="person-detector", daemon=True)
        thread.start()

    def _load_model(self):
        import torch
        from ultralytics import YOLO

        torch.set_num_threads(max(1, config.DETECT_THREADS))
        model_path = config.ROOT / config.DETECT_MODEL
        runtime_model = config.RUNTIME_DIR / config.DETECT_MODEL
        config.RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
        if runtime_model.exists():
            source = str(runtime_model)
        elif model_path.exists():
            source = str(model_path)
        elif config.DETECT_MODEL.endswith(".onnx"):
            source = "yolov8n.onnx"
        else:
            source = config.DETECT_MODEL
        if str(source).endswith(".onnx") and not self._onnx_matches_imgsz(Path(source)):
            pt_model = YOLO("yolov8n.pt")
            pt_model.export(format="onnx", imgsz=config.DETECT_IMGSZ, simplify=True)
            source = "yolov8n.onnx"
        elif not Path(source).exists() and config.DETECT_MODEL.endswith(".onnx"):
            pt_model = YOLO("yolov8n.pt")
            pt_model.export(format="onnx", imgsz=config.DETECT_IMGSZ, simplify=True)
            source = "yolov8n.onnx"
        self.model = YOLO(source)

    def _onnx_matches_imgsz(self, path: Path) -> bool:
        if not path.exists():
            return False
        try:
            import onnxruntime as ort

            session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
            shape = session.get_inputs()[0].shape
            return len(shape) == 4 and int(shape[2]) == config.DETECT_IMGSZ and int(shape[3]) == config.DETECT_IMGSZ
        except Exception:
            return False

    def _frame_size(self) -> tuple[int, int]:
        width = int(config.PREVIEW_WIDTH)
        height = int(round(width * 9 / 16))
        return width, height

    def _local_stream_up(self) -> bool:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.4)
            return sock.connect_ex(("127.0.0.1", config.MTX_RTSP_PORT)) == 0

    def _mark_stream_offline(self) -> None:
        with self.lock:
            self.latest["detector_status"] = "reconnecting"
            self.latest["last_error"] = "Local camera stream is offline"
            self.latest["visible_people"] = 0
            self.latest["people"] = []

    def _start_ffmpeg_reader(self) -> None:
        self._stop_ffmpeg_reader()
        with self.frame_lock:
            self.latest_frame = None
            self.last_frame_at = 0.0
        width, height = self._frame_size()
        url = f"rtsp://127.0.0.1:{config.MTX_RTSP_PORT}/{config.STREAM_PATH}"
        self.ffmpeg_proc = subprocess.Popen(
            [
                config.FFMPEG_BIN,
                "-hide_banner",
                "-loglevel",
                "error",
                "-rtsp_transport",
                "tcp",
                "-i",
                url,
                "-an",
                "-vf",
                f"scale={width}:{height}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "bgr24",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        thread = threading.Thread(target=self._read_frames, name="ai-frame-reader", daemon=True)
        thread.start()

    def _stop_ffmpeg_reader(self) -> None:
        proc = self.ffmpeg_proc
        self.ffmpeg_proc = None
        if proc and proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()

    def _read_frames(self) -> None:
        proc = self.ffmpeg_proc
        if proc is None or proc.stdout is None:
            return
        width, height = self._frame_size()
        frame_bytes = width * height * 3
        while not self.stop.is_set() and proc.poll() is None:
            buf = proc.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape((height, width, 3)).copy()
            with self.frame_lock:
                self.latest_frame = frame
                self.last_frame_at = time.monotonic()

    def _draw(self, frame: np.ndarray, people: list[dict]) -> np.ndarray:
        annotated = frame.copy()
        for person in people:
            x1, y1, x2, y2 = [int(v) for v in person["box"]]
            age = person.get("age")
            gender = person.get("gender") or "unknown"
            if gender in {"male", "female"} and age is not None:
                label = f"ID {person['track_id']}  {gender.title()}, age {age}"
            elif gender in {"male", "female"} and person.get("face_visible"):
                label = f"ID {person['track_id']}  {gender.title()}, age uncertain"
            else:
                label = f"ID {person['track_id']}  face not visible"
            cv2.rectangle(annotated, (x1, y1), (x2, y2), (0, 220, 80), 2)
            cv2.putText(
                annotated,
                label,
                (x1, max(24, y1 - 8)),
                cv2.FONT_HERSHEY_SIMPLEX,
                0.8,
                (0, 220, 80),
                2,
                cv2.LINE_AA,
            )
        stamp = datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S IST")
        cv2.putText(
            annotated,
            f"{config.CAMERA_NAME}  today={self.counter.people_count}  visible={len(people)}  {stamp}",
            (12, 28),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.7,
            (255, 255, 255),
            2,
            cv2.LINE_AA,
        )
        return annotated

    def _detect(self, frame: np.ndarray) -> list[dict]:
        results = self.model.predict(
            frame,
            conf=config.DETECT_CONFIDENCE,
            classes=[PERSON_CLASS_ID],
            verbose=False,
            device="cpu",
            imgsz=config.DETECT_IMGSZ,
        )
        people = self._boxes_from_results(results)
        if not people:
            now = time.monotonic()
            if now - self._last_tile_at >= 2.0:
                self._last_tile_people = self._detect_tiles(frame)
                self._last_tile_at = now
            people = list(self._last_tile_people)
        return self.tracker.update(people)

    def _boxes_from_results(self, results, offset_x: float = 0.0, offset_y: float = 0.0) -> list[dict]:
        people: list[dict] = []
        if not results:
            return people
        boxes = results[0].boxes
        if boxes is None:
            return people
        for box in boxes:
            cls_id = int(box.cls[0]) if box.cls is not None else -1
            if cls_id != PERSON_CLASS_ID:
                continue
            xyxy = box.xyxy[0].tolist()
            people.append(
                {
                    "box": (
                        float(xyxy[0]) + offset_x,
                        float(xyxy[1]) + offset_y,
                        float(xyxy[2]) + offset_x,
                        float(xyxy[3]) + offset_y,
                    ),
                    "confidence": float(box.conf[0]),
                }
            )
        return people

    def _detect_tiles(self, frame: np.ndarray) -> list[dict]:
        height, width = frame.shape[:2]
        tiles = (
            (0, 0, int(width * 0.62), height),
            (int(width * 0.38), 0, width, height),
            (0, int(height * 0.50), int(width * 0.60), height),
        )
        people: list[dict] = []
        for x1, y1, x2, y2 in tiles:
            tile = frame[y1:y2, x1:x2]
            if tile.size == 0:
                continue
            results = self.model.predict(
                tile,
                conf=config.DETECT_CONFIDENCE,
                classes=[PERSON_CLASS_ID],
                verbose=False,
                device="cpu",
                imgsz=config.DETECT_IMGSZ,
            )
            people.extend(self._boxes_from_results(results, x1, y1))
        return people

    def _run(self) -> None:
        try:
            self._load_model()
        except Exception as exc:
            with self.lock:
                self.latest["detector_status"] = "error"
                self.latest["last_error"] = str(exc)
            return

        interval = 1.0 / max(1, config.DETECT_FPS)
        self._start_ffmpeg_reader()
        while not self.stop.is_set():
            started = time.monotonic()
            try:
                if not self._local_stream_up():
                    self._mark_stream_offline()
                    self._stop_ffmpeg_reader()
                    time.sleep(1)
                    continue
                if self.ffmpeg_proc is None or self.ffmpeg_proc.poll() is not None:
                    raise RuntimeError("AI frame reader stopped")
                with self.frame_lock:
                    frame = None if self.latest_frame is None else self.latest_frame.copy()
                    frame_age = time.monotonic() - self.last_frame_at if self.last_frame_at else None
                if frame is None:
                    time.sleep(0.2)
                    continue
                if frame_age is not None and frame_age > 5:
                    raise RuntimeError("AI frame reader stalled")

                if self.counter.rollover_if_needed():
                    self.tracker = IouTracker()
                people = self._detect(frame)
                people = self.attributes.annotate(frame, people)
                people_count = self.counter.observe(
                    [int(person["track_id"]) for person in people],
                    self.tracker.next_id,
                )
                annotated = self._draw(frame, people)
                ok_jpg, encoded = cv2.imencode(".jpg", annotated, [int(cv2.IMWRITE_JPEG_QUALITY), 80])
                now = datetime.now(IST).isoformat()
                elapsed = max(0.001, time.monotonic() - started)
                self._fps_window.append(1.0 / elapsed)
                self._fps_window = self._fps_window[-20:]
                frame_height, frame_width = frame.shape[:2]
                with self.lock:
                    self.latest.update(
                        {
                            "detector_status": "running",
                            "frame_width": int(frame_width),
                            "frame_height": int(frame_height),
                            "visible_people": len(people),
                            "people_count": people_count,
                            "count_date": self.counter.date,
                            "detection_events": people_count,
                            "people": [
                                {
                                    "track_id": p["track_id"],
                                    "confidence": round(p["confidence"], 3),
                                    "box": [round(v, 1) for v in p["box"]],
                                    "gender": p.get("gender") or "unknown",
                                    "age": p.get("age"),
                                    "gender_confidence": p.get("gender_confidence"),
                                    "age_confidence": p.get("age_confidence"),
                                    "face_visible": bool(p.get("face_visible")),
                                }
                                for p in people
                            ],
                            "inference_fps": round(sum(self._fps_window) / len(self._fps_window), 2),
                            "last_error": "",
                            "updated_at": now,
                        }
                    )
                    if people:
                        self.latest["last_detection_at"] = now
                    if ok_jpg:
                        self.overlay_jpeg = encoded.tobytes()
            except Exception as exc:
                with self.lock:
                    self.latest["detector_status"] = "reconnecting"
                    self.latest["last_error"] = str(exc)
                    self.latest["visible_people"] = 0
                    self.latest["people"] = []
                self._start_ffmpeg_reader()
                time.sleep(2)
                continue

            sleep_for = interval - (time.monotonic() - started)
            if sleep_for > 0:
                time.sleep(sleep_for)

        self._stop_ffmpeg_reader()
