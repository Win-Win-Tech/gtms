# Approach-1 API Audit Log — Test Case Matrix

Companion to [API_AUDIT_LOGGER.md](./API_AUDIT_LOGGER.md). Covers middleware → sanitize → Celery persist → Super Admin list/detail APIs → SA web UI.

**Legend — Automation**

| Tag | Meaning |
|---|---|
| **Auto** | Covered by `audit/tests/` (and/or `verify_audit_dry_run`) |
| **Manual** | Staging/prod QA (UI or env/Celery ops) |
| **Partial** | Core logic automated; end-to-end / UI still manual |

**Default preconditions** (unless a row overrides): `AUDIT_API_LOGGING_ENABLED=true`, Celery worker running with Redis broker, `audit` migrations applied, SA user available for read APIs/UI.

---

## A. Feature flag & skip paths

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| A01 | Flag off — no audit | `AUDIT_API_LOGGING_ENABLED=false`; Celery optional | Call any API (e.g. `GET /support/tickets/`) | 200 OK; no `X-Request-ID`; no Celery enqueue; no new `api_audit_logs` row | **Auto** — `MiddlewareDisabledTests`, `MiddlewareFlagOnVsOffTests`, dry-run `4_middleware_disabled` |
| A02 | Flag on — ledger + header | Flag on; Celery up | Same API call | 200 OK; `X-Request-ID` present; Celery `persist_audit_batch` enqueued; row appears after worker | **Partial** — enqueue **Auto**; DB row after worker **Manual**/integration |
| A03 | Instant disable | Flag was on; set false + restart app | New API calls | Existing rows still listable; no new rows; banner on SA UI when list returns `audit_logging_enabled=false` | **Manual** (UI banner); list field **Auto** presence |
| A04 | Skip `/static/` | Flag on | `GET /static/...` | Response OK; no enqueue; no `X-Request-ID` | **Auto** — `test_static_path_skipped_no_enqueue` |
| A05 | Skip `/media/`, `/admin/jsi18n/` | Flag on | Hit those prefixes | Same as A04 | **Auto** |
| A06 | Favicon / other skip prefixes | Flag on; prefixes in `AUDIT_SKIP_PATH_PREFIXES` | Hit configured paths | No audit row | **Manual** if prefix only in settings tuple |

---

## B. Sanitize & payload storage

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| B01 | POST body stored | Flag on | `POST` JSON with non-sensitive fields | `request_payload` contains body fields (or under `body` when query present) | **Auto** — middleware + sanitize |
| B02 | Password / token redacted | Flag on | Login or any POST with `password`, `access_token`, etc. | Values `***REDACTED***`; raw secret never in payload JSON | **Auto** — `SanitizeTests`, login middleware capture |
| B03 | Face / base64 redacted | Flag on | Payload with `face_image` or long base64 | Redacted / `_redacted: base64_or_data_url` | **Auto** — `SanitizeTests` |
| B04 | GET query on endpoint | Flag on | `GET /path/?a=1&b=2` | `endpoint` includes `?a=1&b=2` (up to 512 chars) | **Auto** — `test_get_stores_query_on_endpoint_and_payload` |
| B05 | GET query in `request_payload.query` | Flag on | Same as B04 | `request_payload.query` has sanitized query map; sensitive keys redacted | **Auto** |
| B06 | POST + query both stored | Flag on | `POST /path/?source=web` + JSON body | Endpoint has query; payload has `query` + `body` | **Auto** |
| B07 | String truncation (`AUDIT_MAX_PAYLOAD_CHARS`) | Flag on; default 2000 or override | Oversized string field | Truncated with `…(+N chars)` marker | **Auto** |
| B08 | Endpoint length cap 512 | Flag on | Very long query string | `endpoint` ≤ 512 chars | **Auto** |
| B09 | Multipart file metadata only | Flag on | Multipart upload | `files` meta (`filename`, `size`, `mime_type`); no binary | **Partial** — sanitize code path; recommend **Manual** smoke |
| B10 | List API omits payloads | SA auth | `GET /audit/logs/` | Rows have no `request_payload` / `response_payload` | **Auto** |
| B11 | Detail API includes payloads | SA auth | `GET /audit/logs/<request_id>/` | Full sanitized req/res + `debug_steps` | **Auto** |

---

## C. Device headers & web client

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| C01 | Missing mobile/web headers | Flag on; no `X-Device-ID` etc. | Any audited API | Client gets normal success; audit `device={}`; `user_device` null after persist | **Auto** (middleware empty device); persist null device **Partial** |
| C02 | Headers present → device upsert | Flag on; Celery up | Call with `X-Device-ID`, `X-Client-Type`, … | Device fields in enqueue payload; `user_devices` row linked | **Partial** — headers **Auto**; DB upsert via `PersistBatchTests` |
| C03 | Web axios headers | Frontend running | Browse as logged-in user | Requests carry web device headers from `auditClientHeaders.js` | **Manual** |
| C04 | CORS / `X-Request-ID` visible | Browser | Inspect response headers | `X-Request-ID` exposed to JS if configured | **Manual** |

---

## D. Login user attribution & logout

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| D01 | Login populates USER | Flag on | Successful `POST /auth/login/` | Audit row `user_id` set (request.user, response id, or email lookup) | **Auto** — `_resolve_user_id` + middleware login capture |
| D02 | Failed login — no user attribution | Flag on | Bad password → 401 | `user_id` null; password still redacted | **Auto** — resolve tests |
| D03 | Non-login anonymous | Flag on | Unauthenticated API | `user_id` null unless auth middleware set user | **Auto** (resolve skip) |
| D04 | Authenticated API attributes user | Flag on; JWT/session | Authenticated GET/POST | `user_id` = request.user | **Partial** / **Manual** E2E |
| D05 | Logout audited (API ledger) | Flag on | `POST /auth/logout/` with refresh | Ledger row for logout endpoint; status 200 | **Manual** (Approach-1); auth **session** close is separate flag |
| D06 | Auth session vs API audit flags | Independent flags | Enable one/both/neither | Session ledger ≠ API ledger; either can run alone | **Auto** — `authapp/tests/test_auth_sessions.py` for sessions; A01/A02 for API |

---

## E. Super Admin list / detail / filters

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| E01 | Unauthenticated list | — | `GET /audit/logs/` | 401/403 | **Auto** |
| E02 | Support / non-SA forbidden | Support or admin user | List + detail | 403 | **Auto** |
| E03 | SA list OK | Super Admin | `GET /audit/logs/` | 200; pagination; `audit_logging_enabled` | **Auto** |
| E04 | SA detail OK | Super Admin; known `request_id` | `GET /audit/logs/<id>/` | Payloads + steps + employee_code | **Auto** |
| E05 | Detail 404 | SA | Random UUID | 404 | **Auto** |
| E06 | Filter `employee_code` | Seeded row | `?employee_code=EMP-1001` | Match; miss → empty | **Auto** |
| E07 | Filter `request_id` | Seeded row | Exact id | Single row / empty | **Auto** |
| E08 | Filter `status_code` class | Seeded 200 | `2xx` / `5xx` / exact `200` | Class and exact work | **Auto** |
| E09 | Filter `endpoint` icontains | Seeded | `?endpoint=support` | Match | **Auto** |
| E10 | Filter `http_method`, `device_id`, `client_type` | Seeded | Query params | Match / empty as appropriate | **Auto** |
| E11 | Filter date range / user email | Seeded | `date_from`/`date_to`, `user=` | Correct subset | **Manual** or extend Auto |
| E12 | UI route guard | Non-SA browser session | Open `/audit-logs` | Redirect to dashboard | **Manual** |

---

## F. Celery / Redis / durability

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| F01 | Celery worker healthy | Redis + worker | Audited call | Row + debug steps appear within seconds | **Manual** |
| F02 | Broker / enqueue failure | Flag on; force enqueue exception | Audited call | **API still 200**; audit dropped; server log exception; no client error | **Auto** — `test_celery_enqueue_failure_does_not_break_response` |
| F03 | Worker down (enqueue succeeds, no consume) | Redis up, worker stopped | Audited call | API OK; messages queue; **no/new rows delayed** until worker starts | **Manual** |
| F04 | Persist creates models | Unit call `persist_audit_batch` | Pass payload with device + steps | `ApiAuditLog` + `ExecutionDebugLog` + `UserDevice` | **Auto** — `PersistBatchTests` |
| F05 | Retention beat | Beat scheduled | Wait / run `cleanup_old_audit_logs` | Old rows removed per retention settings | **Manual** |

---

## G. SA UI — endpoint display & payload panels

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| G01 | Table endpoint truncated | SA UI; rows with long URL/query | Open Audit Logs list | Cell shows path / short preview with ellipsis (`path?…`); **not** full query sprawl | **Manual** (UI) |
| G02 | Table tooltip full URL | Same | Hover endpoint cell | Tooltip shows full `endpoint` from API | **Manual** |
| G03 | Expanded detail full endpoint | Same | Expand row | Detail shows **full** endpoint including query string (all methods) | **Manual** |
| G04 | Request payload panel GET | GET audit with query | Expand detail | Panel shows `request_payload` including `query` (API shape) | **Manual** |
| G05 | Request payload panel POST | POST audit | Expand detail | Panel shows body (and query if any); secrets redacted | **Manual** |
| G06 | Response + timeline | Row with `audit_print` steps | Expand | Response JSON + ordered timeline | **Manual** |
| G07 | Filters in UI | Seeded data | Filter employee_code / request_id / status | List matches API behavior | **Manual** |
| G08 | Logging-disabled banner | Flag off; existing rows | Open UI | Amber banner about `AUDIT_API_LOGGING_ENABLED`; rows still listed | **Manual** |

---

## H. Dry-run / enable prep

| ID | Scenario | Preconditions | Steps | Expected | Automation |
|---|---|---|---|---|---|
| H01 | `verify_audit_dry_run` | Flag **false**; no DB writes needed | `python manage.py verify_audit_dry_run` | All checks PASS | **Auto** (management command) |
| H02 | Staging enable checklist | Migrated; Celery; dry-run PASS | Follow API_AUDIT_LOGGER enable steps | Smoke login, punch, ticket, etc. produce rows | **Manual** |

---

## Automated test map (repo)

| Area | Location |
|---|---|
| Sanitize | `audit/tests/test_sanitize.py` |
| Models / context / persist / flag / login user | `audit/tests/test_models_and_context.py` |
| Middleware GET/POST/query/skip/headers/Celery fail | `audit/tests/test_middleware_capture.py` |
| SA list/detail/filters | `audit/tests/test_audit_api.py` |
| Dry-run plumbing | `audit/management/commands/verify_audit_dry_run.py` |
| Auth login sessions (separate flag) | `authapp/tests/test_auth_sessions.py` |

Run (when a Django test DB is available):

```bash
cd gtms/patrol_backend
python manage.py test audit.tests --verbosity=2
python manage.py verify_audit_dry_run
```

---

## Suggested staging smoke order

1. A01 → A02 → F01  
2. B02 (login) → D01 → C03  
3. B04/B05 (GET with filters) → G01–G05  
4. E06–E08 via UI filters (G07)  
5. F02 or F03 once (ops resilience)  
6. A03 disable check  

---

## Organization filter + browser timezone (added)

| ID | Scenario | Expected | Auto / Manual |
|---|---|---|---|
| **E13** | Filter `organization=<location UUID>` | Only logs whose user belongs to that org | Auto |
| **E14** | Filter `organization=none` / `no_org` | Anonymous + users with null location | Auto |
| **E15** | List/detail with `X-Timezone` / `timezone=Asia/Kolkata` | `created_at` (+ debug steps) ISO with `+05:30`; response echoes `timezone` | Auto |
| **E16** | Default / `include_superadmin=false` | Super Admin actor logs hidden | Auto |
| **E17** | `include_superadmin=true` / `superadmin_logs=include` | Super Admin actor logs listed | Auto |
| **G09** | SA UI Organization filter incl. **No organization** | Chip + filtered list | Manual |
| **G10** | SA UI Time column matches browser local wall clock | After enabling audit + Celery, times match local TZ (not UTC) | Manual |
| **G11** | SA UI Super Admin logs Exclude (default) / Include | Exclude hides SA traffic; Include shows it | Manual |
