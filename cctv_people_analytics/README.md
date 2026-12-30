# CCTV people analytics (isolated)

Independent Camera-2 live-stream and people-counting service.

This folder does not change existing GTMS modules, APIs, database tables, or frontend.

## Phase 1

- Read Camera-2 RTSP from environment variables
- Decode the real camera stream
- Transcode HEVC to H.264 for browser playback
- Publish through an isolated MediaMTX instance
- Serve a token-protected preview page
- Reconnect automatically if FFmpeg or the camera drops

## Phase 2

- YOLOv8n ONNX person-only detection on CPU
- A person is kept only when detection confidence is at least 75%
- Configurable confidence threshold and 2-5 FPS inference
- Live preview draws a green outline around each detected person
- Overlay preview with bounding boxes, confidence, tracking ID, and visible count
- Detection statistics API at `/api/detections`

## Daily people count

- The people count increases only when a new person is found
- The same person staying in view is not counted again
- The count resets to zero at midnight Asia/Kolkata
- A same-day restart keeps the saved count
- Visible people are labeled with estimated age and gender when a face can be read from the Camera-2 crop
- The preview card beside People count reports each visible person as Female or Male, with an estimated age
- Age and gender come from the FastFace EfficientNetV2-S model after the face is aligned or cropped
- Age is shown from the recent face estimates. A face that stays unreadable is reported as face not visible
- A person facing away, or with no readable face, is reported as face not visible
- The face detector and age model download into `runtime/models` on first start if they are missing

## Run

```bash
cd cctv_people_analytics
python3 -m venv .venv
.venv/bin/pip install torch torchvision --index-url https://download.pytorch.org/whl/cpu
.venv/bin/pip install -r requirements.txt
# Windows also needs the tzdata package for Asia/Kolkata timestamps.
# .venv\Scripts\python -m pip install tzdata
# If yolov8n.onnx is missing:
# .venv/bin/python -c "from ultralytics import YOLO; YOLO('yolov8n.pt').export(format='onnx', imgsz=640)"
cp .env.example .env
# edit .env with the real RTSP URL and a preview token
# On Windows also set CCTV_MEDIAMTX_BIN to the full path of mediamtx.exe.
# If ffmpeg is not on PATH, set CCTV_FFMPEG_BIN to the full path of ffmpeg.exe.
.venv/bin/python supervisor.py
```

Open:

```text
http://127.0.0.1:18080/?token=YOUR_TOKEN
```

The browser never receives the RTSP URL or camera password.

## Existing GTMS MediaMTX

The current GTMS live view uses ports 8554 / 8888 / 8889 / 9997.
This service uses 18554 / 18888 / 18889 / 19997 so the two gateways stay separate.
If a previous Camera-2 MediaMTX is still running, the supervisor stops that leftover process before starting a new one. It does not rewrite `runtime/mediamtx.yml` while MediaMTX is watching the file.
