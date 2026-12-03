# API Audit Logger (Approach 1)

Request-centric audit for Smart Patrol HTTP APIs: device registry, one API ledger row per call, and optional in-request debug steps. The legacy `dashboard.GlobalAuditLog` (AttendanceCheckin signal writers) has been removed; use this Approach-1 `audit` app for API audit.

## Feature flag

| Setting | Default | How to enable |
|---|---|---|
| `AUDIT_API_LOGGING_ENABLED` | `False` | Set env `AUDIT_API_LOGGING_ENABLED=true` (preferred), **or** set `AUDIT_API_LOGGING_ENABLED = True` in `settings.py`. Env wins when set. |

When the flag is **off**, `ApiAuditMiddleware` is a no-op (no `X-Request-ID`, no Celery enqueue, no DB writes). `audit_print` still buffers only when middleware started a request context (i.e. flag on).

Other knobs (optional):

- `AUDIT_API_LOG_RETENTION_DAYS` (default `180`)
- `AUDIT_DEBUG_LOG_RETENTION_DAYS` (default `45`)
- `AUDIT_DEBUG_ERROR_RETENTION_DAYS` (default `90`)
- `AUDIT_MAX_PAYLOAD_CHARS` (default `2000`) — sanitized req/res size cap per ledger row
- `AUDIT_SKIP_PATH_PREFIXES` — `/static/`, `/media/`, `/admin/jsi18n/`, `/favicon.ico`

## Final enable checklist (staging → production)

Do **not** flip the flag in git until you are ready to enable on an environment. Recommended sequence:

1. **Migrate** (once per environment):
   ```bash
   python manage.py migrate audit
   ```
2. **Confirm Celery worker + beat** are running (persist + retention tasks).
3. **Dry-run** (no DB writes; must PASS with flag still off):
   ```bash
   python manage.py verify_audit_dry_run
   ```
4. **Staging enable**
   - Set `AUDIT_API_LOGGING_ENABLED=true` in the staging environment (env var preferred).
   - Restart app servers and Celery workers/beat.
   - Smoke: login, attendance punch, ticket create, visitor entry, livetracking last-known + alert read, device-token register, one notify path.
   - In Admin / DB: confirm one `api_audit_logs` row per call and matching `execution_debug_logs` steps on the same `request_id`.
5. **Production enable** (after staging looks healthy)
   - Same env flag + restart app/workers.
6. **Instant disable** (no code rollback): set `AUDIT_API_LOGGING_ENABLED=false` (or unset + settings default `False`) and restart app/workers.

## `X-Request-ID`

On every audited request (flag on), the middleware:

1. Generates a UUID `request_id`
2. Attaches it to the request / contextvars
3. Returns it on the response as `X-Request-ID`

Use that id in Admin / DB to join:

- `api_audit_logs.request_id` (one row per HTTP call)
- `execution_debug_logs.request_id` (N step rows)

## Optional client headers

Clients **do not** need a new API version. Headers are optional; missing device headers still produce an API ledger row with `user_device = null`.

| Header | Purpose |
|---|---|
| `X-Client-Type` | `mobile` or `web` |
| `X-Platform` | `Android`, `iOS`, or `Web` |
| `X-OS-Version` | OS version string |
| `X-Device-ID` | Stable device / fingerprint id (**required to upsert** `user_devices`) |
| `X-Browser-Name` | Browser name (web) |
| `X-Browser-Version` | Browser version (web) |
| `X-App-Version` | App / web build version |

CORS allows the request headers above and exposes `X-Request-ID` for browser clients.

### Web client (`gtms_frontend`)

The shared axios client (`src/api/client.js`) attaches the headers above on **every** API request via `src/utils/auditClientHeaders.js`:

- `X-Client-Type: web`, `X-Platform: Web`
- `X-Device-ID`: stable UUID in `localStorage` key `gtms_web_device_id`
- `X-App-Version`: `WEB_APP_VERSION` from `src/config/config.js`
- `X-Browser-Name` / `X-Browser-Version` / `X-OS-Version`: lightweight `navigator.userAgent` parse

### Super-Admin read APIs + UI

| Endpoint | Access | Purpose |
|---|---|---|
| `GET /audit/logs/` | Super Admin | Paginated list (`page`, `page_size` ≤ 50). Filters: `request_id`, `user_id`, `user`/`user_email`, `employee_code`/`employee_id` (icontains on `User.employee_code`), `http_method`, `status_code` (exact or `2xx`/`4xx`/`5xx`), `endpoint` (icontains), `ip_address`, `date_from`/`date_to`, `client_type`, `device_id`. Response includes `audit_logging_enabled`. |
| `GET /audit/logs/<request_id>/` | Super Admin | Detail: sanitized req/res payloads + ordered `execution_debug_logs` + device summary |

Web UI: Super Admin menu **Audit Logs** → `/audit-logs` (list/filter + detail dialog with Request / Response / Timeline). SUPPORT and other roles cannot access these APIs or the screen.

No write/update/delete APIs — ledger is append-only.

## Safety

- Passwords, tokens, access/refresh, authorization, secrets, face blobs, and long base64 are redacted before storage.
- Multipart uploads store file metadata only (`filename`, `size`, `mime_type`).
- FCM device tokens are never logged in full (`token_fingerprint` only); notification title/body PII is not dumped into debug context (ids + type + counts).
- Audit failures never fail the real API. If Celery enqueue fails, the audit batch is dropped and logged.
- Tables are append-oriented in app code; Django Admin is read-only (no add/change/delete).
- Livetracking WebSocket traffic is **not** audited by this middleware (HTTP endpoints only; no per-GPS ping flood).
- Support ticket **EMAIL** remains disabled (`support.notifications.EMAIL_EVENTS` is empty). Do not re-enable when turning on API audit.

## Sync vs async notifications (`parent_request_id`)

`request_id` lives in **Python contextvars for the current HTTP request thread**.

| How notification runs | Same `request_id`? |
|---|---|
| **Sync inside the request** (view/service calls notify before response returns) | **Yes.** `audit_print` joins the same buffer and flushes with that API row. |
| **Async Celery / background** (`.delay()`, beat, worker) | **No by default.** Workers do not inherit contextvars. Pass `parent_request_id` in task kwargs when enqueueing from HTTP (`notifications.audit_helpers.capture_parent_request_id` + `notifications.tasks.notify_user_async`). Background-only beat jobs omit parent. |
| **Separate HTTP call** (client hits a notifications API) | **No.** That call gets its **own** new `request_id`. |

## Ops

- Retention Celery beat task: `audit.tasks.cleanup_old_audit_logs` (daily).
- Migrate: `python manage.py migrate audit`
- Verify without DB writes: `python manage.py verify_audit_dry_run`
- Enable on staging first, smoke critical flows, then production.

## Developer helper

```python
from audit.context import audit_print

audit_print("validated ticket", level="INFO", context={"ticket_id": str(ticket.id)})
```

Each `audit_print` stamps its own `created_at` at call time (not flush time). No per-step DB write; steps flush with the API row via `persist_audit_batch`.

Enqueue notify from HTTP with correlation:

```python
from notifications.audit_helpers import capture_parent_request_id
from notifications.tasks import notify_user_async

notify_user_async.delay(
    str(user.id),
    notif_type,
    title,
    body,
    data=payload,
    parent_request_id=capture_parent_request_id(),
)
```
