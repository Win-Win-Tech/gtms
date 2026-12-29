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

## Run

```bash
cd cctv_people_analytics
cp .env.example .env
# edit .env with the real RTSP URL and a preview token
python3 supervisor.py
```

Open:

```text
http://127.0.0.1:18080/?token=YOUR_TOKEN
```

The browser never receives the RTSP URL or camera password.

## Existing GTMS MediaMTX

The current GTMS live view uses ports 8554 / 8888 / 8889 / 9997.
This service uses 18554 / 18888 / 18889 / 19997 so the two gateways stay separate.
