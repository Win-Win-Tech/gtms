# Backend Python packages — disk usage (AWS migration)

Measured from local venv: `gtms/venv`  
Date context: Dec 2026  

| Item | Size |
|---|---:|
| Python venv (`gtms/venv`) | **~1.68 GB** |
| InsightFace model cache (`~/.insightface`) | **~280 MB** |
| YOLO vehicle weights (`patrol_backend/yolov8n.pt`) | **~6.2 MB** |
| Plate YOLO (local file under `visitor/ai/weights/`) | Not found in this checkout (may download via Ultralytics Hub / `VISITOR_AI_PLATE_WEIGHTS` on first run) |

**AWS tip:** plan **≥ 5–10 GB** free for venv + models + media + logs.

Requirements sources:

- Core freeze: `patrol_backend/requirements.txt`
- Face (optional): `patrol_backend/requirements-face-attendance.txt`
- Visitor / vehicle AI (optional): `patrol_backend/visitor/requirements-visitor-ai.txt`

---

## ANPR + vehicle packages

Used by `visitor/anpr/*` and `visitor/ai/*` (CCTV ANPR: vehicle detect → plate YOLO → RapidOCR → Celery queue `anpr`).

| Package | Version (installed) | Size | Role |
|---|---|---:|---|
| **torch** | 2.13.0+cpu | **496.7 MB** | YOLO / ANPR inference |
| **opencv-python** | 5.0.0.93 | **112.8 MB** | Camera frames, crops, CV |
| **onnxruntime** | 1.28.0 | **42.6 MB** | RapidOCR backend |
| **numpy** | 2.4.5 | **50.4 MB** | Arrays (shared) |
| **rapidocr-onnxruntime** | 1.4.4 | **15.6 MB** | Plate OCR (ANPR) |
| **pillow** | 11.3.0 | **15.1 MB** | Images (shared) |
| **torchvision** | 0.28.0+cpu | **14.2 MB** | Vision helpers |
| **ultralytics** | 8.4.115 | **8.5 MB** | YOLOv8 vehicle + plate detect |
| **ultralytics-thop** | 2.1.6 | **179 KB** | Ultralytics dependency |
| **celery / redis** | — | ~6 MB | ANPR OCR queue worker |

### Listed in requirements but NOT installed in this venv

| Package | Notes |
|---|---|
| `paddlepaddle` | In `visitor/requirements-visitor-ai.txt` / freeze — **not installed** here |
| `paddleocr` | Same — ANPR path uses **RapidOCR**, not Paddle |

If you install Paddle on AWS, expect **extra hundreds of MB–GB**. Prefer the current RapidOCR path unless Paddle is required.

### Vehicle overstay / movement reports

Django app code only (`visitor/vehicle_*.py`, reports). **No separate pip package.**

### ANPR model files to copy / re-download on AWS

| File / path | Size | Notes |
|---|---:|---|
| `patrol_backend/yolov8n.pt` | ~6.2 MB | Vehicle COCO YOLO |
| Plate weights (`VISITOR_AI_PLATE_WEIGHTS` or `visitor/ai/weights/*.pt`) | varies | Copy from current server if present |

---

## Face attendance packages

| Package | Size | Role |
|---|---:|---|
| face_recognition_models | **125.9 MB** | Legacy face models |
| scipy | **129.1 MB** | Numeric / face deps |
| faiss-cpu | **74.6 MB** | Embedding index |
| onnx | **22.5 MB** | InsightFace |
| dlib-bin | **7.7 MB** | Legacy face |
| insightface | **5.8 MB** | Face match (code) |
| uniface | **1.0 MB** | Liveness |
| face-recognition | **90 KB** | Legacy API |
| `~/.insightface` cache | **280.1 MB** | Runtime models (outside venv) |

---

## Stack grouping (for AWS instance roles)

| Stack | Approx share | Needed if… |
|---|---:|---|
| **Core API** (Django / DRF / JWT / CORS / Celery / Redis / MySQL / Channels) | **~100–150 MB** | Always |
| **ANPR + vehicle OCR** (torch, ultralytics, opencv, onnxruntime, rapidocr) | **~700+ MB** | CCTV ANPR / visitor vehicle OCR |
| **Face attendance** (insightface, faiss, face models, scipy extras) | **~400+ MB** + 280 MB cache | Face punch |
| **Visitor ID OCR extras** | RapidOCR already covered; Paddle optional | ID card OCR |

---

## Full installed pip list (by size)

Sizes are from `site-packages` distribution mapping on this machine. Related folders can overlap slightly when shared; use **venv total ~1.68 GB** as the install budget.

| Package | Version | Size |
|---|---|---:|
| torch | 2.13.0+cpu | 496.7 MB |
| polars-runtime-32 | 1.43.2 | 176.0 MB |
| scipy | 1.18.1 | 129.1 MB |
| face_recognition_models | 0.3.0 | 125.9 MB |
| opencv-python | 5.0.0.93 | 112.8 MB |
| faiss-cpu | 1.13.2 | 74.6 MB |
| sympy | 1.14.0 | 67.2 MB |
| numpy | 2.4.5 | 50.4 MB |
| onnxruntime | 1.28.0 | 42.6 MB |
| autobahn | 25.12.2 | 38.1 MB |
| pillow_heif | 0.21.0 | 33.1 MB |
| matplotlib | 3.11.1 | 33.0 MB |
| Twisted | 25.5.0 | 29.6 MB |
| daphne | 4.2.1 | 29.5 MB |
| Django | 5.2.6 | 29.3 MB |
| twilio | 9.8.5 | 23.7 MB |
| scikit-image | 0.26.0 | 23.3 MB |
| onnx | 1.23.2 | 22.5 MB |
| SQLAlchemy | 2.0.45 | 17.1 MB |
| rapidocr-onnxruntime | 1.4.4 | 15.6 MB |
| fonttools | 4.63.0 | 15.5 MB |
| pillow | 11.3.0 | 15.1 MB |
| networkx | 3.6.1 | 15.0 MB |
| torchvision | 0.28.0+cpu | 14.2 MB |
| pip | 26.2.1 | 10.3 MB |
| cryptography | 46.0.4 | 9.7 MB |
| lxml | 6.1.3 | 8.9 MB |
| ultralytics | 8.4.115 | 8.5 MB |
| polars | 1.43.2 | 8.3 MB |
| reportlab | 4.4.6 | 7.9 MB |
| dlib-bin | 20.0.1.post1 | 7.7 MB |
| setuptools | 80.10.2 | 7.3 MB |
| shapely | 2.1.2 | 6.2 MB |
| insightface | 2.1 | 5.8 MB |
| mpmath | 1.3.0 | 4.4 MB |
| djangorestframework | 3.16.1 | 3.8 MB |
| celery | 5.4.0 | 3.1 MB |
| redis | 7.0.1 | 3.1 MB |
| prompt_toolkit | 3.0.52 | 2.9 MB |
| protobuf | 7.35.1 | 2.5 MB |
| aiohttp | 3.13.2 | 2.4 MB |
| ImageIO | 2.38.1 | 2.4 MB |
| tifffile | 2026.10.15 | 2.4 MB |
| python-docx | 1.2.0 | 2.2 MB |
| zope.interface | 8.2 | 2.1 MB |
| openpyxl | 3.1.5 | 1.9 MB |
| pyasn1_modules | 0.4.2 | 1.7 MB |
| ml_dtypes | 0.6.0 | 1.7 MB |
| fsspec | 2026.4.0 | 1.6 MB |
| kombu | 5.5.4 | 1.6 MB |
| Jinja2 | 3.1.6 | 1.1 MB |
| pytz | 2025.2 | 1.1 MB |
| uniface | 4.2.1 | 1.0 MB |
| num2words | 0.5.14 | 1.0 MB |
| pyparsing | 3.3.2 | 974 KB |
| greenlet | 3.3.0 | 966 KB |
| cffi | 2.0.0 | 963 KB |
| nvidia-ml-py | 13.610.43 | 955 KB |
| cloudinary | 1.44.1 | 938 KB |
| geopy | 2.4.1 | 879 KB |
| urllib3 | 2.5.0 | 874 KB |
| psutil | 7.2.2 | 840 KB |
| typing_extensions | 4.15.0 | 832 KB |
| click | 8.3.0 | 816 KB |
| pyasn1 | 0.6.2 | 815 KB |
| python-crontab | 3.3.0 | 751 KB |
| contourpy | 1.3.3 | 740 KB |
| python-dateutil | 2.9.0.post0 | 739 KB |
| billiard | 4.2.2 | 720 KB |
| PyYAML | 6.0.3 | 719 KB |
| docopt | 0.6.2 | 700 KB |
| six | 1.17.0 | 681 KB |
| click-plugins | 1.1.1.2 | 677 KB |
| tzdata | 2025.2 | 644 KB |
| idna | 3.11 | 639 KB |
| wcwidth | 0.2.14 | 629 KB |
| mysqlclient | 2.2.7 | 629 KB |
| pyOpenSSL | 25.3.0 | 504 KB |
| charset-normalizer | 3.4.4 | 502 KB |
| tqdm | 4.70.0 | 500 KB |
| packaging | 25.0 | 477 KB |
| django-celery-beat | 2.8.1 | 450 KB |
| attrs | 25.4.0 | 445 KB |
| yarl | 1.22.0 | 437 KB |
| pycparser | 3.0 | 434 KB |
| requests | 2.32.5 | 423 KB |
| hyperlink | 21.0.0 | 412 KB |
| amqp | 5.3.1 | 395 KB |
| Automat | 25.4.16 | 387 KB |
| sqlparse | 0.5.3 | 341 KB |
| djangorestframework_simplejwt | 5.5.1 | 340 KB |
| geographiclib | 2.1 | 336 KB |
| PyMySQL | 1.1.2 | 325 KB |
| cbor2 | 5.8.0 | 306 KB |
| certifi | 2025.10.5 | 300 KB |
| cron_descriptor | 2.0.6 | 292 KB |
| filelock | 3.29.0 | 282 KB |
| msgpack | 1.1.2 | 243 KB |
| pyclipper | 1.4.0 | 241 KB |
| sqlparams | 6.2.0 | 231 KB |
| flatbuffers | 25.12.19 | 218 KB |
| Incremental | 24.11.0 | 211 KB |
| multidict | 6.7.0 | 208 KB |
| wheel | 0.47.0 | 205 KB |
| channels | 4.3.2 | 198 KB |
| kiwisolver | 1.5.0 | 189 KB |
| colorama | 0.4.6 | 185 KB |
| ultralytics-thop | 2.1.6 | 179 KB |
| PyJWT | 2.10.1 | 176 KB |
| asgiref | 3.9.1 | 153 KB |
| txaio | 25.12.2 | 145 KB |
| frozenlist | 1.8.0 | 145 KB |
| constantly | 23.10.4 | 141 KB |
| channels_redis | 4.3.0 | 133 KB |
| propcache | 0.4.1 | 131 KB |
| py-ubjson | 0.16.1 | 108 KB |
| et_xmlfile | 2.0.0 | 107 KB |
| ujson | 5.11.0 | 104 KB |
| face-recognition | 1.3.0 | 90 KB |
| django-db-connection-pool | 1.2.6 | 89 KB |
| aiohappyeyeballs | 2.6.1 | 84 KB |
| django-cors-headers | 4.9.0 | 71 KB |
| service-identity | 24.2.0 | 71 KB |
| django-timezone-field | 7.1 | 68 KB |
| aiohttp-retry | 2.9.1 | 67 KB |
| MarkupSafe | 3.0.3 | 63 KB |
| click-repl | 0.3.0 | 57 KB |
| vine | 5.1.0 | 53 KB |
| cycler | 0.12.1 | 51 KB |
| lazy-loader | 0.6 | 44 KB |
| aiosignal | 1.4.0 | 35 KB |
| click-didyoumean | 0.3.1 | 17 KB |

---

## Migration checklist (packages / models)

1. Create venv on AWS; install from `requirements.txt` (CPU torch first if reinstalling visitor AI).
2. Copy or re-download:
   - `~/.insightface` (or allow first face punch to download)
   - `yolov8n.pt`
   - plate YOLO weights if used on current server
3. Run Redis + Celery (default queue + `anpr` queue if ANPR enabled).
4. Do **not** install Paddle unless required — current ANPR uses RapidOCR.
5. Re-measure with `du -sh venv` after install; sizes can differ slightly by OS/wheel.
