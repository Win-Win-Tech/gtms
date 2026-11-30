# Support Ticketing — Close API delta

Share this with web/mobile for the **close permission** change on `RESOLVED` / `REFERRED_BACK`.

| | |
|---|---|
| **Auth** | `Authorization: Bearer <JWT>` |
| **Base** | `/support/` |
| **Envelope** | `{ "status": "success\|error", "message": "...", "data": ... }` |

No new endpoint. No change to request body for close.  
`POST /support/tickets/<id>/actions/` is **unchanged** (close is still not an `action` — it stays on the dedicated close API because of optional multipart evidence).

---

## What changed

### Who may close

| Status | Before | Now |
|---|---|---|
| `RESOLVED` | Creator, or current assignee / Super Admin | **Creator, or any support user** |
| `REFERRED_BACK` | Creator, or Super Admin only | **Creator, or any support user** |

Assignee lock does **not** apply to close. Other support users may still be blocked from pickup / assign / resolve / refer-back / comment when another agent owns the ticket.

### Detail response — new field

| Field | Type | Meaning |
|---|---|---|
| `can_close` | `boolean` | `true` when this viewer may call close on the ticket right now |

Use `can_close` to show/enable the Close button.  
Do **not** infer close permission from `can_act` alone — a non-assignee support user can have `can_act: false` and `can_close: true` on `RESOLVED`.

`can_act` is unchanged (still assignee-locked for workflow updates).

---

## Endpoint (unchanged path)

```http
POST /support/tickets/<ticket_id>/close/
```

JSON or multipart. Comment and evidence media remain optional.

### Request (JSON example)

```bash
curl -sS -X POST "https://HOST/support/tickets/TICKET_ID/close/" \
  -H "Authorization: Bearer ACCESS_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{ "comment": "Closing after confirm" }'
```

### Request (multipart evidence — optional)

Same as before: `comment`, `assets`, `audio` (Incident-parity multi-file fields).

### Success response

```json
{
  "status": "success",
  "message": "Ticket closed",
  "data": {
    "id": "TICKET_ID",
    "ticket_number": "SP-2026-00104",
    "status": "CLOSED",
    "auto_closed": false,
    "closed_at": "2026-12-01T00:30:00+05:30",
    "status_entered_at": "2026-12-01T00:30:00+05:30",
    "can_act": false,
    "can_close": false,
    "current_assignee": null
  }
}
```

(`data` is the full ticket detail payload; only key fields shown above.)

### Error examples

Wrong status (not `RESOLVED` / `REFERRED_BACK`):

```json
{
  "status": "error",
  "message": "Only RESOLVED or REFERRED_BACK tickets can be closed (current: IN_PROGRESS).",
  "data": {}
}
```

Caller is neither creator nor support:

```json
{
  "status": "error",
  "message": "Only the ticket creator or a support user can close this ticket.",
  "data": { "code": "forbidden" }
}
```

---

## Detail GET — `can_close` examples

```http
GET /support/tickets/<ticket_id>/
```

### Support peer on another agent’s `RESOLVED` ticket

```json
{
  "status": "success",
  "data": {
    "id": "TICKET_ID",
    "status": "RESOLVED",
    "current_assignee": "<assignee_user_id>",
    "can_act": false,
    "can_close": true
  }
}
```

→ Show Close; hide/disable assign/resolve/refer-back for this viewer.

### Creator on `REFERRED_BACK`

```json
{
  "status": "success",
  "data": {
    "id": "TICKET_ID",
    "status": "REFERRED_BACK",
    "current_assignee": null,
    "can_act": true,
    "can_close": true,
    "referred_back_reason": "Need a clearer photo"
  }
}
```

→ Show Close and Reopen (creator reopen rules unchanged).

### After close

```json
{
  "status": "CLOSED",
  "can_close": false,
  "auto_closed": false
}
```

---

## Client checklist

1. On detail, if `can_close === true`, show **Close** (optional comment/media).
2. Do not require `can_act === true` to enable Close.
3. Keep using `POST /support/tickets/<id>/close/` — not `/actions/`.
4. Creator + any support may close `RESOLVED` and `REFERRED_BACK`.
5. `auto_closed` is still only `true` for the 24h Celery auto-close job; manual close is `false`.

---

## Related docs

- Full mobile delta: [`SUPPORT_TICKETING_MOBILE_DELTA.md`](./SUPPORT_TICKETING_MOBILE_DELTA.md)
- Broader API notes: [`support_ticketing_api.md`](./support_ticketing_api.md)
