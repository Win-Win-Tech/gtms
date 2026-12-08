# Mobile handoff: logout + audit headers

Short contract for the GTMS mobile app. Login is unchanged: `POST /auth/login/`.  
SA-only audit/session list APIs are out of scope — see [API_AUDIT_LOGGER.md](./API_AUDIT_LOGGER.md) / [AUTH_SESSIONS.md](./AUTH_SESSIONS.md).

---

## 1. `POST /auth/logout/`

**Auth (either is enough):**

| Source | Notes |
|---|---|
| `Authorization: Bearer <access>` | Preferred so audit middleware records the user |
| Body `refresh` and/or `refresh_token` | Required when access is expired (401 teardown) so logout can still audit + blacklist |

**Optional body fields:**

| Field | Values / notes |
|---|---|
| `refresh` / `refresh_token` | Same refresh string; either key works (send both if convenient) |
| `logout_reason` (alias `end_reason`) | `manual_logout` \| `token_expire` \| `client_teardown` (default if omitted: `unknown`) |

**When to call:**

| Event | `logout_reason` |
|---|---|
| User taps logout | `manual_logout` |
| Access/refresh invalid / 401 teardown | `token_expire` |
| App forced session clear (optional) | `client_teardown` |

**Client rule:** fail-open — if the logout call fails or times out, still clear local tokens and continue.

**Success (HTTP 200):**

```json
{
  "status": "success",
  "message": "Logout successful",
  "data": { "refresh_blacklisted": true }
}
```

`refresh_blacklisted` is `false` when no refresh was sent, blacklist is unavailable, or blacklist was skipped.

**Error shapes (same envelope):**

| HTTP | `message` (typical) |
|---|---|
| 401 | `Authentication required` / `User not found` |
| 500 | Unexpected server error string |

---

## 2. Headers on every API (login, logout, authenticated)

Missing headers do **not** break APIs. Send them for audit device attribution and auth-session pairing when server flags are on.

| Header | Mobile example | Required? |
|---|---|---|
| `Authorization` | `Bearer <access>` | Required on authenticated APIs; preferred on logout |
| `Content-Type` | `application/json` | Required on JSON POST bodies |
| `X-Client-Type` | `mobile` | Optional (recommended) |
| `X-Platform` | `Android` or `iOS` | Optional (recommended) |
| `X-Device-ID` | Stable install/device id | Optional for success; needed to upsert `user_devices` / improve session match |
| `X-App-Version` | `2.4.1` | Optional (recommended) |
| `X-OS-Version` | `14` / `17.2` | Optional (recommended) |
| `X-Timezone` | `Asia/Kolkata` (IANA) | Optional; used by Super-Admin audit read APIs to return times in the client zone |

Web-only (do not invent for mobile): `X-Browser-Name`, `X-Browser-Version`.

Keep `X-Device-ID` stable across launches so logout can pair to the same session as login.

---

## 3. Curl examples

**Logout (manual):**

```bash
curl -s -X POST "http://localhost:8000/auth/logout/" \
  -H "Content-Type: application/json" \
  -H "Authorization: Bearer <access>" \
  -H "X-Client-Type: mobile" \
  -H "X-Platform: Android" \
  -H "X-Device-ID: android-stable-id" \
  -H "X-App-Version: 2.4.1" \
  -H "X-OS-Version: 14" \
  -d "{\"refresh\":\"<refresh>\",\"refresh_token\":\"<refresh>\",\"logout_reason\":\"manual_logout\"}"
```

**Authenticated GET with headers:**

```bash
curl -s "http://localhost:8000/auth/mobile/profile/" \
  -H "Authorization: Bearer <access>" \
  -H "X-Client-Type: mobile" \
  -H "X-Platform: Android" \
  -H "X-Device-ID: android-stable-id" \
  -H "X-App-Version: 2.4.1" \
  -H "X-OS-Version: 14"
```
