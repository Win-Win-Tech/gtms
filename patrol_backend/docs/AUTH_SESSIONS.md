# Auth Login Sessions (Option B)

Optional login/logout session ledger. Separate from Approach-1 API audit (`ApiAuditLog`). Sessions do **not** store `request_id` and never store raw access/refresh tokens (only `refresh_jti` for pairing).

## Feature flag

| Setting | Default | How to enable |
|---|---|---|
| `AUTH_SESSION_LOGGING_ENABLED` | `False` | Set env `AUTH_SESSION_LOGGING_ENABLED=true` (preferred), **or** set `AUTH_SESSION_LOGGING_ENABLED = True` in `settings.py`. Env wins when set. |

| Flag | Login / logout behavior |
|---|---|
| **False** (default) | Exactly as today — **no** `auth_sessions` DB writes |
| **True** | Successful login opens a session row; logout closes a matching open session |

Session create/close errors are **fail-open**: they are logged and never break login/logout.

Independent of `AUDIT_API_LOGGING_ENABLED` — enable either, both, or neither.

### Enable locally

```bash
# from gtms/patrol_backend
python manage.py migrate authapp

# preferred
set AUTH_SESSION_LOGGING_ENABLED=true
# PowerShell: $env:AUTH_SESSION_LOGGING_ENABLED="true"

# restart the Django process / workers after changing env
```

Or temporarily in `patrol_backend/settings.py`:

```python
AUTH_SESSION_LOGGING_ENABLED = True
```

## Implicit create — `POST /auth/login/`

There is **no** public create POST for sessions. When the flag is on and credentials succeed, the backend sync-creates an open `auth_sessions` row from:

- User snapshots: `employee_code`, `email`, `name`, `role`
- Headers: `X-Client-Type`, `X-Device-ID`, `X-Platform`, `X-App-Version`
- Client IP
- `refresh_jti` from the issued refresh token (not the raw token)

If the same `user` + `device_id` already has an open session, it is closed with `end_reason=superseded` before opening the new one.

Login response shape is unchanged (access / refresh / profile).

### Example (login)

```bash
curl -s -X POST "http://localhost:8000/auth/login/" \
  -H "Content-Type: application/json" \
  -H "X-Client-Type: web" \
  -H "X-Platform: Web" \
  -H "X-Device-ID: web-stable-uuid" \
  -H "X-App-Version: gtms-web-1.0.0" \
  -d "{\"email\":\"user@example.com\",\"password\":\"secret\"}"
```

## Close — `POST /auth/logout/`

When the flag is on, after successful auth resolution (Bearer access and/or refresh body), the backend closes a matching open session.

**Match order:** `refresh_jti` → `user` + `device_id` → `user` + `client_type` → latest open for user.

### Body

| Field | Required | Notes |
|---|---|---|
| `refresh` / `refresh_token` | Recommended | Used for blacklist + jti match |
| `logout_reason` / `end_reason` | Optional | Maps to `end_reason` (see choices below) |

### `end_reason` values

`manual_logout` | `token_expire` | `client_teardown` | `superseded` | `expired_unclosed` | `unknown`

Aliases accepted: `manual`, `token_expired`, `teardown`, etc.

Web client (`gtms_frontend`):

- Manual logout (Dashboard) → `logout_reason=manual_logout`
- 401 / token-invalid teardown (`client.js`) → `logout_reason=token_expire`

### Example (logout)

```bash
curl -s -X POST "http://localhost:8000/auth/logout/" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <access>" \
  -H "X-Client-Type: web" \
  -H "X-Platform: Web" \
  -H "X-Device-ID: web-stable-uuid" \
  -H "X-App-Version: gtms-web-1.0.0" \
  -d "{\"refresh\":\"<refresh>\",\"logout_reason\":\"manual_logout\"}"
```

## Super Admin list / detail

Same permission style as audit logs (`IsSuperAdmin` / `is_superuser` / role `superadmin`).

### `GET /auth/sessions/`

Query params:

| Param | Description |
|---|---|
| `user_id` | Exact user UUID |
| `employee_code` | icontains on session snapshot |
| `date_from` / `date_to` | Filter on `logged_in_at` (date or ISO datetime) |
| `client_type` | e.g. `web`, `mobile` |
| `status` | `open` \| `closed` \| `all` (default `all`) |
| `page` / `page_size` | Pagination (default 25, max 50) |

Response extras: `pagination`, `auth_session_logging_enabled`.

```json
{
  "status": "success",
  "message": "Auth sessions fetched",
  "data": [
    {
      "id": "a1b2c3d4-e5f6-7890-abcd-ef1234567890",
      "user_id": "…",
      "employee_code": "EMP-1001",
      "email": "user@example.com",
      "name": "Jane Guard",
      "role": "guard",
      "logged_in_at": "2026-05-01T08:00:00Z",
      "logged_out_at": "2026-05-01T17:00:00Z",
      "duration_seconds": 32400,
      "status": "closed",
      "end_reason": "manual_logout",
      "client_type": "web",
      "device_id": "web-stable-uuid",
      "platform": "Web",
      "app_version": "gtms-web-1.0.0",
      "ip_address": "203.0.113.10",
      "user_device_id": null,
      "refresh_jti": "abc…",
      "created_at": "…",
      "updated_at": "…"
    }
  ],
  "pagination": {
    "page": 1,
    "page_size": 25,
    "total": 1,
    "total_pages": 1
  },
  "auth_session_logging_enabled": true
}
```

Open sessions return `"status": "open"` and `"duration_seconds": null`.

### `GET /auth/sessions/<uuid:id>/`

Same row shape as a list item (detail).

```bash
curl -s "http://localhost:8000/auth/sessions/?status=open&client_type=web" \
  -H "Authorization: Bearer <superadmin-access>"
```

## Client headers (sessions + Approach-1 audit)

Headers are **optional for API success**. They improve device attribution, `user_devices` upsert (audit), and session pairing quality.

| Header | Purpose |
|---|---|
| `Authorization: Bearer …` | Authenticated APIs / logout with access |
| `X-Client-Type` | `mobile` or `web` |
| `X-Platform` | `Android`, `iOS`, or `Web` |
| `X-Device-ID` | Stable device / fingerprint id |
| `X-App-Version` | App / web build version |
| `X-OS-Version` | OS version (audit device registry) |
| `X-Browser-Name` / `X-Browser-Version` | Browser (web / audit) |

See also [API_AUDIT_LOGGER.md](./API_AUDIT_LOGGER.md) for Approach-1 ledger behavior and the curl examples section there. Mobile team one-pager: [MOBILE_LOGOUT_AND_AUDIT_HEADERS.md](./MOBILE_LOGOUT_AND_AUDIT_HEADERS.md).

### Example — normal authenticated API call

```bash
curl -s "http://localhost:8000/auth/mobile/profile/" \
  -H "Authorization: Bearer <access>" \
  -H "X-Client-Type: mobile" \
  -H "X-Platform: Android" \
  -H "X-Device-ID: android-stable-id" \
  -H "X-App-Version: 2.4.1" \
  -H "X-OS-Version: 14"
```

## Safety / schema notes

- Do **not** change `ApiAuditLog` schema for sessions.
- Do **not** resurrect `GlobalAuditLog`.
- Table: `auth_sessions` / model `AuthLoginSession` in `authapp`.
- Migrate: `python manage.py migrate authapp`
