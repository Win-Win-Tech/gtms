# Vehicle Management — Mobile API

Service-store vehicle check-in and checkout with photo proof. This module is separate from Visitor.

| | |
|---|---|
| **Auth** | `Authorization: Bearer <JWT>` |
| **Base** | `{API_BASE_URL}` |
| **Content-Type** | `multipart/form-data` for check-in and checkout; JSON for list/detail |

All APIs require a logged-in user. Super Admin bypasses role checks. Detailed roles need the **Vehicle Management** page and the matching action (`view`, `checkin`, `checkout`, `export`). Legacy roles with empty `page_access` are allowed, same as other new pages.

Site access uses the same helpers as visitor v5 (`authapp/site_access.py`). Create requires `site_id`. List, detail, checkout, and export only return jobs for sites the caller may use.

Vehicle numbers are normalized before compare and store: strip, uppercase, remove spaces. `ka 01 ab 1234` is stored as `KA01AB1234`.

Status is `checked_in` or `checked_out`. Only one open `checked_in` job is allowed per vehicle number per site.

Saved photos are not replaced or deleted.

---

## 1. Prefill vehicle number (existing extract API)

Do not add a second OCR engine. Use the existing visitor extract endpoint.

### `POST /visitors/ai/extract-v2/`

Hit the AI base URL (`AI_API_BASE_URL`), the same host the web check-in form uses.

**Multipart**

| Field | Required | Notes |
|-------|----------|--------|
| `type` | Yes | `vehicle` |
| `image` | Yes | One photo file |

**200 response**

```json
{
  "type": "vehicle",
  "found": true,
  "number": "KA01AB1234",
  "confidence": 0.91
}
```

If extraction fails (`found` is false or the call errors), staff type the vehicle number. Check-in still requires a vehicle number.

---

## 2. Check in

### `POST /vehicles/jobs/checkin/`

**Multipart**

| Field | Required | Notes |
|-------|----------|--------|
| `site_id` | Yes | Site UUID. Caller must be allowed to use this site. |
| `vehicle_number` | Yes | Normalized on the server. |
| `photos` | Yes | One or more image files. Repeat the field for each photo. `photo` is also accepted. |
| `customer_name` | No | |
| `phone` | No | |
| `checkin_remarks` | No | `remarks` is also accepted. |

**201** returns the job, including photo URLs.

**400 examples**

Missing site:

```json
{ "site_id": ["This field is required."] }
```

Missing vehicle number:

```json
{ "vehicle_number": ["This field is required."] }
```

Missing photos:

```json
{ "photos": ["At least one check-in photo is required."] }
```

Duplicate open job for the same vehicle at the same site:

```json
{
  "error": "This vehicle already has an open check-in at this site. Check it out before checking in again.",
  "open_job_id": "xxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxxxxxx"
}
```

---

## 3. List jobs

### `GET /vehicles/jobs/`

Requires **view**.

| Query | Required | Notes |
|-------|----------|--------|
| `search` | No | Matches vehicle number, customer name, or phone |
| `status` | No | `checked_in`, `checked_out`, or omit / `all` |
| `date_filter` | No | `today` (default), `this_week`, `this_month`, `custom`, `all` |
| `start_date` | If custom | `YYYY-MM-DD` |
| `end_date` | If custom | `YYYY-MM-DD` |
| `location_id` | No | Organisation UUID |
| `site_id` | No | Site UUID. Omit or `all` for header All |

Date filters use the same timezone helpers as the visitor list. The filter is applied to check-in time.

**200** — JSON array of jobs. List rows include photo counts. Photo file URLs are on detail.

---

## 4. Job detail

### `GET /vehicles/jobs/<id>/`

Requires **view**. Caller must be allowed to use the job’s site.

**200** includes:

- Job fields, status, times, remarks, site
- `checkin_photos` and `checkout_photos` arrays: `{ id, stage, file_url, uploaded_at }`
- `photos` (all stages)
- `checkin_photo_count`, `checkout_photo_count`

`file_url` is an absolute media URL.

**404** `{ "error": "Job not found" }`

---

## 5. Check out

### `POST /vehicles/jobs/<id>/checkout/`

Requires **checkout**. Job must currently be `checked_in`.

**Multipart**

| Field | Required | Notes |
|-------|----------|--------|
| `photos` | Yes | One or more image files. Repeat the field for each photo. |
| `checkout_remarks` | No | `remarks` is also accepted. |

Checkout photos are added. Existing check-in photos stay on the job.

**400** if the job is already checked out, or if no checkout photo is sent:

```json
{ "photos": ["At least one checkout photo is required."] }
```

**200** returns the updated job with both photo sets.

---

## 6. Export

Requires **export**. Same filters as the list.

### `GET /vehicles/jobs/export/`

Excel (`.xlsx`).

### `GET /vehicles/jobs/export-pdf/`

PDF. Response is `Content-Type: application/pdf` with `Content-Disposition: attachment`.

Export columns: vehicle number, customer, phone, status, check-in time, checkout time, remarks, site, check-in photo count, check-out photo count.

---

## 7. Permissions

| Action | Used by |
|--------|---------|
| `view` | List and detail |
| `checkin` | `POST /vehicles/jobs/checkin/` |
| `checkout` | `POST /vehicles/jobs/<id>/checkout/` |
| `export` | Excel and PDF |

A role without check-in cannot create a job.

---

## 8. Report email

Report code: `vehicle_jobs` (Vehicle Jobs). Supports PDF, Excel, and site-wise send. Existing report codes are unchanged.
