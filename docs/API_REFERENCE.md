# REST API reference

The development API origin is `http://localhost:8000`. Paths below are relative to that origin and include their registered trailing slash. Use the exact slash on write requests. Django's slash-redirect middleware is unsuitable for replaying a write body. The [frontend routes](../frontend/src/App.tsx) use separate browser paths. [Swagger](http://localhost:8000/swagger/) and [ReDoc](http://localhost:8000/redoc/) expose the generated schema. This reference includes custom actions and permissions that the schema may not fully describe.

## Contents

- [Conventions and authentication](#conventions-and-authentication)
- [Authentication and profile](#authentication-and-profile)
- [Email ownership and verification](#email-ownership-and-verification)
- [Password recovery](#password-recovery)
- [Notification preferences](#notification-preferences)
- [Timezone configuration](#timezone-configuration)
- [Jobs](#jobs)
- [Applications and archive](#applications-and-archive)
- [Application activity and reminders](#application-activity-and-reminders)
- [Documents and attachments](#documents-and-attachments)
- [Personal analytics](#personal-analytics)
- [Administrative job management and staff analytics](#administrative-job-management-and-staff-analytics)
- [Service and discovery routes](#service-and-discovery-routes)

## Conventions and authentication

- **Public** means no account required. Some public actions accept optional JWT identity or recognize a browser session as described below. JWT authentication can reject an invalid bearer header even on an otherwise public endpoint. Omit the header for public calls when no identity is needed.
- **Bearer** means `Authorization: Bearer <ACCESS_JWT>`. `is_staff` is required on staff routes. User-owned endpoints look up records under the caller's ID. A valid token for another account generally gets 404 for an owned resource. A missing or expired required token gives 401 and a valid ordinary token against staff-only operations gives 403.
- **CSRF** means start with `GET /api/auth/csrf/`, retain the `csrftoken` cookie, and echo its value in `X-CSRFToken` on protected POST requests. Browser cross-origin requests must send credentials and originate from a configured frontend origin. Use a consistent host spelling for cookies. Refresh and logout read the HttpOnly `squareone_refresh` cookie under `/api/auth/`. The cookie itself does not authorize Bearer routes. Preserve updated cookies after refresh. CSRF failures can return a Django 403 HTML response.
- JSON is the normal request and response format. File upload uses multipart form data. IDs in data and paths are positive integer primary keys unless specified. Dates use `YYYY-MM-DD` and datetimes include an offset. For endpoints with no documented filter or body, send none.
- Ordinary router list endpoints paginate by `page` at 10 items per page. The response includes `count`, `next`, `previous`, and `results`. Follow a non-null next link until complete. Invalid pages normally return 404. Explicit array actions below are unpaginated.
- Typical validation errors are HTTP 400 with field keys, for example `{"status":"Select a valid application status."}` or a list of messages for a serializer field. Other errors generally have a `detail` string. Security workflows may return a `result` state. For throttled requests, respect 429 and `Retry-After` when present. Unsupported methods return 405.

Read-only example:

```bash
curl --fail-with-body 'http://localhost:8000/api/jobs/?page=1'
```

For an authenticated request, log in with the CSRF flow below and extract `access` from the JSON into a private shell or client variable. The example reads the caller's identity. Keep real bearer credentials and cookie jars private.

```bash
curl --fail-with-body 'http://localhost:8000/api/auth/me/' \
  -H "Authorization: Bearer ${SQUAREONE_ACCESS_JWT}"
```

All write examples below are for isolated development data. A configured SES backend can send real mail for registration, email ownership requests, password-reset requests, and qualifying resume uploads.

## Authentication and profile

| Method and path | Access | Body and result |
| --- | --- | --- |
| `GET /api/auth/csrf/` | Public | 200 with `{"detail":"CSRF cookie initialized."}` and a CSRF cookie. |
| `POST /api/auth/register/` | Public + CSRF | Required `username`, `password`, `password_confirm`. Optional `email` can be blank. Username is unique, passes Django's username validation, and is at most 150 characters. Passwords must match and pass Django validation. Normalized email is at most 254 characters. Returns 201 with identity and `email_verification_pending: true` when an email was supplied. Creates notification defaults and can request email verification. No automatic login. Invalid input or username collision gives 400. Registration throttle is 10/hour per source. |
| `POST /api/auth/login/` | Public + CSRF | Requires `username` and `password`. 200 with `access` and `user` identity, plus the refresh cookie. Invalid credentials or inactive account return 401, missing required fields 400. Login throttle is 20/minute per source. |
| `POST /api/auth/refresh/` | Public + CSRF, valid refresh cookie required | Empty body. 200 with new `access` and rotated refresh cookie. The prior refresh is blacklisted. Missing, invalid, expired, rotated, or password-revoked refresh gives 401. |
| `POST /api/auth/logout/` | Public + CSRF | Empty body. Blacklists a usable presented refresh and clears its cookie. Responds 204 even if the cookie is missing or invalid. Existing access JWTs can remain valid until expiry unless the account or password changes. |
| `GET /api/auth/me/` | Bearer | 200 with `id`, `username`, and `is_staff`. There is no generic profile PATCH. Use the separate email, timezone, and preference endpoints. |

**Session-creating example payload:** `POST /api/auth/login/`, with the CSRF cookie and header.

```json
{
  "username": "demo_seeker",
  "password": "<ACCOUNT_PASSWORD>"
}
```

```json
{
  "access": "<ACCESS_JWT>",
  "user": {
    "id": 12,
    "username": "demo_seeker",
    "is_staff": false
  }
}
```

The access token lasts 10 minutes. The refresh cookie is HttpOnly, SameSite Lax, with path `/api/auth/` and a seven-day lifetime. Secure is configured through `AUTH_COOKIE_SECURE`. Refresh and logout can send `Set-Cookie` to replace or expire it.

## Email ownership and verification

Email state is `{"verified_email":null,"pending_email":"seeker@example.com"}`, with either property null when absent. Submission normalizes email to lowercase, and verified uniqueness is case-insensitive. Change and remove require the current password, up to 4,096 characters. Unsuccessful authentication gives 401. Password mismatch gives a 400 `password` error. State conflicts give 409. Delivery request responses can include `delivery` equal to `accepted`, `unavailable`, or `uncertain`. Accepted confirms backend acceptance.

| Method and path | Access | Body and result |
| --- | --- | --- |
| `GET /api/auth/email/` | Bearer | 200 with the caller's email state. No-cache headers. |
| `POST /api/auth/email/add/` | Bearer | Required `email` (valid address, at most 254 chars). 200 with state and delivery. Requires no existing verified or pending email, otherwise 409. |
| `POST /api/auth/email/change/` | Bearer | Required `email` and `password`. 200 with state and delivery. Requires existing email state and a different address, otherwise 409. The current verified address stays active until confirmation. |
| `POST /api/auth/email/resend/` | Bearer | Empty body. Requires a pending address, otherwise 409. 200 with state and delivery. A new issuance replaces the previous token. |
| `POST /api/auth/email/cancel/` | Bearer | Empty body. 200 with state and `canceled` boolean. Clears only a pending change and its credential, if present. |
| `POST /api/auth/email/remove/` | Bearer | Required `password`. 200 with state. Clears verified ownership and the pending credential. Previously issued recovery material for that ownership loses validity. |
| `POST /api/auth/email/verify/` | Public, optional Bearer | Required `token`, a 43-character URL-safe verification credential. 200 `{"result":"verified"}`, 410 `{"result":"expired"}` at or after the 24-hour expiration, or 400 `{"result":"unavailable"}` for invalid, consumed, conflicting ownership, or wrong signed-in account. Explicit POST consumes a successful credential. |

The verification send budgets are 30/source/hour, 10/account/hour, and 5/recipient/hour, with a 60-second account cooldown. Change and remove additionally share password-attempt limits of 50/source and 10/account per 15 minutes. Verification confirmation is capped at 60/source per 15 minutes. Rate checks can return 429 independently of input validation. Registration can return pending status when a send was throttled or unavailable.

**Write example for an existing account with no email:** `POST /api/auth/email/add/` with `{"email":"seeker@example.com"}`. This can send a verification message to the submitted address under the active delivery policy.

## Password recovery

Recovery POSTs are public and require CSRF, and responses are sent with no-cache headers. The browser may present its existing bearer or refresh credentials. A valid session belonging to a different account, or two valid sessions identifying different accounts, blocks validation or confirmation. Expired or invalid browser sessions do not by themselves block recovery.

| Method and path | Body | Result and side effects |
| --- | --- | --- |
| `POST /api/auth/password-reset/request/` | Required `email` (valid, at most 254 characters). | 200 `{"result":"received"}` for syntactically valid requests inside the source budget, including unknown or ineligible emails and suppressed sends. Malformed email gives 400. An eligible request can issue a new selector and email a one-hour credential to the verified address. |
| `POST /api/auth/password-reset/validate/` | Required `request` (UUID selector) and `token` (signed credential). | 200 `{"result":"valid"}`, 410 `{"result":"expired"}`, or 400 `{"result":"unavailable"}`. Does not consume the credential. |
| `POST /api/auth/password-reset/confirm/` | Required `request`, `token`, `password`, and `password_confirm`. Passwords must match, be at most 4,096 characters, and pass Django validation. | 200 `{"result":"reset"}` updates the password, consumes the selector, clears pending email verification, and expires the refresh cookie. 410 for an authentic expired credential, 400 for an unavailable credential or invalid new password fields. Password validation failures leave the valid credential available. No session is issued on reset. |

The request budget is 30/source/hour, 5/recipient/hour, and 5/account issuances/hour, with a one-minute account cooldown. A source-wide refusal returns 429. Recipient and account limits retain the generic response. Validate and confirm limit 60 and 30 attempts per source per 15 minutes, respectively. The reset token is issued by the mail workflow and binds to the current selector, password, and verified ownership. A completed reset invalidates previous access and refresh JWT credentials across sessions.

**Password-changing example payload:** `POST /api/auth/password-reset/confirm/`, with the correct CSRF cookie and header. Substitute credential placeholders privately.

```json
{
  "request": "<RESET_REQUEST_UUID>",
  "token": "<RESET_TOKEN>",
  "password": "<NEW_PASSWORD>",
  "password_confirm": "<NEW_PASSWORD>"
}
```

## Notification preferences

Both endpoints require Bearer and are scoped to the caller. Responses contain `resume_upload_confirmation_emails` and `application_reminder_emails`, each defaulting to `true`. Reading may initialize the preference row with defaults. Responses use no-cache headers.

| Method and path | Contract |
| --- | --- |
| `GET /api/auth/notification-preferences/` | 200 with both preferences. |
| `PATCH /api/auth/notification-preferences/` | JSON object with either or both keys and strict booleans. Unknown keys, strings, numbers, or null preferences give 400. 200 returns both saved values. Re-enabling reminder emails starts a new eligibility period. |

**Write example:** `{"resume_upload_confirmation_emails":false}` turns off that confirmation while leaving reminder preferences intact.

## Timezone configuration

All endpoints require Bearer and work on the caller's preferences and schedules. Timezone IDs must be supported IANA names from the installed database. Aliases may canonicalize, for example `Etc/UTC` to `UTC`. Unknown body fields on timezone serializers give 400. The standard state is:

```json
{
  "timezone": "America/Chicago",
  "source": "browser",
  "initialized": true,
  "revision": 1
}
```

The source can also be `manual`, `browser_restored`, `fallback`, or null. Uninitialized state returns `UTC` and revision 0.

| Method and path | Input | Response or effect |
| --- | --- | --- |
| `GET /api/auth/timezone/` | No query fields. | 200 timezone state. Query fields give 400. |
| `GET /api/auth/timezones/` | None. | 200 `{"timezones":[...]}` with sorted canonical names. |
| `POST /api/auth/timezone/initialize/` | Required `timezone` string or null. | 200 timezone state. Initializes from the browser only while unset. Null initializes UTC fallback. Reliable initial timezone can initialize future legacy reminders. |
| `POST /api/auth/timezone/reminder-preview/` | Required `due_date`, optional nullable `due_time`. | 200 schedule display plus `timezone_state`. Calculates the instant without writing a reminder. Invalid dates or an unrepresentable schedule give 400. |
| `POST /api/auth/timezone/change-preview/` | Required `timezone`, optional `source` (`manual` default or `browser_restored`). | 200 with `current`, target `timezone`, `affected_count`, and optional `example`. The example compares `current`, `preserve_absolute`, and `preserve_local` display values. No timezone change. |
| `POST /api/auth/timezone/change/` | Fields from change preview, required nonnegative `expected_revision`, optional `schedule_policy` (`preserve_absolute` or `preserve_local`). | 200 with state and `adjustments` counts for `gap` and `overlap`. 409 `stale_timezone` with `current` for stale revisions, or `policy_required` with `preview` if a choice is needed. Returning the same initialized target is idempotent. 400 if local-time recalculation makes a future reminder overdue or exceeds the supported scheduling range. |

A schedule display includes `scheduled_email_at` (UTC), `local_at` (with offset), `timezone`, `abbreviation`, and `adjustment` (empty string, `gap`, or `overlap`). Date-only reminders use 09:00 local. See [timezone scheduling](ARCHITECTURE.md#timezone-and-reminder-scheduling) for recalculation and revision rules.

**Timezone-changing example:** `POST /api/auth/timezone/change/` with the caller's most recent revision.

```json
{
  "timezone": "America/New_York",
  "source": "manual",
  "expected_revision": 1,
  "schedule_policy": "preserve_absolute"
}
```

## Jobs

Public job records contain `id`, `title`, `company`, `location`, `description`, and `created_at`. On create and PUT, title, company and location are required nonblank strings up to 200 characters, and description is required nonblank text. PATCH accepts a subset. ID and creation time are read-only.

| Method and path | Access | Response and side effects |
| --- | --- | --- |
| `GET /api/jobs/` | Public | 200 paginated active listings, newest first. `page` is supported. The frontend implements keyword/location filtering over fetched records. |
| `GET /api/jobs/{id}/` | Public | 200 job, or 404 if archived or absent. |
| `POST /api/jobs/` | Staff Bearer | 201 job. Creates an active listing. Invalid or missing fields give 400. |
| `PUT /api/jobs/{id}/`, `PATCH /api/jobs/{id}/` | Staff Bearer | 200 updated job. Active jobs only. Invalid input gives 400 and archived jobs give 404. Existing application snapshots are preserved. |
| `DELETE /api/jobs/{id}/` | Staff Bearer | 204, sets `deleted_at` on the active listing. A second delete through the public resource sees 404. Use the staff routes to restore. |

## Applications and archive

Every route in this section requires Bearer, operates on the caller's applications, and returns 404 for an absent or unowned detail. Application responses include `id`, `owner`, `job`, `job_title`, `company`, `source`, `location`, `external_job_url`, `work_arrangement`, `employment_type`, `status`, `applied_date`, `notes`, `archived_at`, `created_at`, `updated_at`, and nullable `next_reminder` (`id`, `title`, `due_date`, `due_time`). The summary chooses the first enabled reminder, including overdue ones.

| Field | Write rules |
| --- | --- |
| `job` | Optional active job ID on creation. Null or omitted creates a manual record. Omitting a new job on update is required because the original relationship is immutable. |
| `job_title`, `company` | Required for a manual create, nonblank and up to 200 characters. Editable for manual records. Omit both for a linked create or update. Linked values come from the original job snapshot. |
| `location`, `external_job_url` | Optional blank strings. Up to 200 characters for each, with URL validation for nonblank URLs. |
| `work_arrangement` | Blank or `remote`, `hybrid`, `on_site`. |
| `employment_type` | Blank or `full_time`, `part_time`, `internship`, `contract`. |
| `status` | `saved` (default), `applied`, `interviewing`, `offered`, `accepted`, `rejected`, `withdrawn`, or `closed`. Any listed status may follow any other. |
| `applied_date`, `notes` | Optional nullable ISO date and optional blank text, respectively. |
| Read-only | `id`, `owner`, `source` (`squareone` or `manual`), archive and audit timestamps, and `next_reminder`. |

| Method and path | Query/body and result |
| --- | --- |
| `GET /api/applications/` | `page`, `archive_state=active\|archived\|all` (default active), optional single `status`, and `search` (title/company substring). 200 paginated, newest first. Invalid status/archive state gives 400. |
| `POST /api/applications/` | Linked create with `job`, or manual create with `job_title` and `company`. Optional personal fields above. 201 with application, creates a timeline event. Archived or unknown job ID and invalid fields give 400. |
| `GET /api/applications/{id}/` | 200 application, including an archived application owned by the caller. |
| `PUT /api/applications/{id}/`, `PATCH /api/applications/{id}/` | 200 with saved application. PATCH is suitable for any subset of the editable fields. The model serializer allows omissions of optional fields on PUT. A status change creates a timeline event. Attempting to replace the job or edit linked identity fields gives 400. |
| `DELETE /api/applications/{id}/` | 204 permanent delete. Removes activity, reminders, delivery records under those reminders, and attachment links. Library documents remain. |
| `GET /api/applications/duplicates/` | Query positive `job` ID or both `job_title` and `company`. With job ID supplied, server uses that job's title and company for matching. Returns 200 array of `id`, `job`, `job_title`, `company`, `source`, `status`, `archived_at` across active and archived records. Invalid or missing identity criteria give 400. |
| `POST /api/applications/{id}/archive/` | Optional `reminder_action` is `continue` (default) or `pause`. 200 application with archive state. Pause disables any enabled reminders. Adds a timeline event on transition and is idempotent when already archived. Invalid action gives 400. |
| `POST /api/applications/{id}/restore/` | Optional `reminder_action` is `enable` (default) or `disable`. 200 application with cleared archive state. Applies the selected bulk reminder state, logs an event on transition, and is idempotent if already active. Invalid action gives 400. |

**Write examples:** Create a linked application with `{"job":42}` or a manual application with the following payload to `POST /api/applications/`.

```json
{
  "job_title": "Platform Engineer",
  "company": "Example Robotics",
  "location": "Chicago, IL",
  "external_job_url": "https://example.com/careers/platform-engineer",
  "work_arrangement": "hybrid",
  "employment_type": "full_time",
  "status": "applied",
  "applied_date": "2026-12-02",
  "notes": "Prepare examples for the first interview."
}
```

## Application activity and reminders

All routes require Bearer and an owned application. A nested reminder ID must belong to that application. Activity entries contain `id`, `event_type`, `previous_status`, `new_status`, `description`, and `created_at`. Event types are `created`, `status_changed`, `archived`, and `restored`.

A reminder create needs nonblank `title` (at most 200 characters) and `due_date`. Optional fields are `due_time` (local time, e.g. `14:30:00`, or null), `note` (blank allowed), and `enabled` (default true). An optional write-only boolean `reschedule` forces recalculation on edit even if due inputs are unchanged. Responses include `id`, the editable display fields, `created_at`, `updated_at`, `scheduled_email_at`, `schedule_timezone`, `schedule_revision`, and nullable `email_schedule` with the current display described in [timezone configuration](#timezone-configuration).

| Method and path | Contract |
| --- | --- |
| `GET /api/applications/{id}/activity/` | 200 ordered activity array, oldest first. |
| `GET /api/applications/{id}/reminders/` | 200 array of reminders, including disabled ones, ordered by due date, due time, and ID. |
| `POST /api/applications/{id}/reminders/` | Reminder payload. 201 reminder and initial schedule. 400 invalid fields or out-of-range schedule. |
| `PATCH /api/applications/{id}/reminders/{reminder_id}/` | Partial reminder payload. 200 reminder. Changing due inputs or explicitly rescheduling creates a new revision. Re-enabling advances its eligibility start time. Invalid fields give 400. |
| `DELETE /api/applications/{id}/reminders/{reminder_id}/` | 204 permanent removal and cascade of its delivery ledger. |
| `POST /api/applications/{id}/reminder-control/` | Required JSON boolean `enabled`. 200 with `enabled` and number of changed rows in `affected`. Invalid input gives 400. |

**Write example:** `POST /api/applications/42/reminders/` using `{"title":"Follow up with recruiting","due_date":"2027-01-12","due_time":"14:30:00","enabled":true}`. The response is a schedule record. Provider delivery depends on eventual worker eligibility.

## Documents and attachments

All routes require Bearer and document ownership. Attachment routes also require ownership of the application. Document records include `id`, `original_filename`, `display_name`, `category`, `category_label`, `file_extension`, `file_size` in bytes, `content_type`, `uploaded_at`, and `linked_applications` (entries with `id`, `job_title`, `company`, `attached_at`). The S3 key is internal. Categories are `resume`, `cover_letter`, `certificate`, `transcript`, and `other`.

| Method and path | Contract |
| --- | --- |
| `GET /api/documents/` | 200 paginated, newest first. Optional `page`, `search` (display/original name), and `category`. Invalid category gives 400. |
| `POST /api/documents/` | Multipart `file` required, optional `category` (default `other`) and nonblank `display_name` (defaults to sanitized filename). Supports nonempty PDF/DOCX/DOC up to 10 MiB with format checks. 201 document, 400 invalid input, or 503 storage failure. A new resume upload may send a confirmation after commit. |
| `GET /api/documents/{id}/` | 200 metadata, or 404 if absent or unowned. |
| `PATCH /api/documents/{id}/` | Optional `display_name` (nonblank, 255 chars max, sanitized) and `category`. 200 updated metadata, 400 invalid fields. Changes metadata only. |
| `DELETE /api/documents/{id}/` | Deletes object first and cascades metadata links afterward. 204 on success, 503 for reported S3 deletion failure, with metadata preserved on the latter. |
| `POST /api/documents/{id}/access/` | Optional `disposition` is `attachment` (default) or `inline`. 200 includes `url`, `expires_in: 300`, and actual `disposition`. Only PDF supports inline. 400 for invalid disposition and 503 for signing/storage configuration failure. |
| `GET /api/applications/{id}/documents/` | 200 array of linked document records. |
| `POST /api/applications/{id}/documents/` | Required positive integer `document_id`. 201 with attached document metadata. Duplicate attachment or invalid ID gives 400. A nonexistent or different owner's document gives 404. |
| `DELETE /api/applications/{id}/documents/{document_id}/` | 204 removes the attachment link only. 404 if that link or an owned resource is absent. |

**Upload example. This writes a real S3 object and may send an email.** Use an isolated S3 and account setup and a locally prepared synthetic PDF.

```bash
curl --fail-with-body 'http://localhost:8000/api/documents/' \
  -H "Authorization: Bearer ${SQUAREONE_ACCESS_JWT}" \
  -F 'file=@synthetic-resume.pdf;type=application/pdf' \
  -F 'category=resume' \
  -F 'display_name=Example Resume'
```

## Personal analytics

`GET /api/applications/analytics/` requires Bearer and calculates only the caller's data. No body or pagination. Successful response is 200. Invalid filters give 400.

| Query parameter | Values |
| --- | --- |
| `status` | Repeat the key for multiple valid application statuses. Omit for all statuses. A single empty value selects none. |
| `archive_state` | `all` (default), `active`, or `archived`. |
| `date_range` | `all_time` (default), `last_7`, `last_30`, `last_90`, `last_365`, or `custom`. |
| `start_date`, `end_date` | Both required for custom and invalid for other modes. ISO dates, inclusive, ordered, at most 3,660 days in total. |

Each non-status filter can occur at most once. Unknown filters are rejected, apart from DRF's `format` renderer selection. Example read query: `/api/applications/analytics/?status=applied&status=interviewing&archive_state=all&date_range=last_30`.

- `summary` contains `total_tracked`, `active`, and `archived`.
- `charts` contains `status_distribution`, `work_arrangement_distribution`, `employment_type_distribution`, `location_distribution`, `job_title_distribution`, and `company_distribution` with `{key,label,count}` items. `applications_over_time` has `{bucket_start,count}` items.
- `metadata` contains `has_applications`, normalized `filters`, resolved `date_range`, `date_semantics`, and `time_series` boundaries and granularity. If an empty filtered view occurs, `has_applications` can still indicate that the account has records outside the filter.

General charts use `created_at` UTC boundaries, and the time series uses `applied_date` with adaptive buckets. See [analytics calculations](ARCHITECTURE.md#analytics).

## Administrative job management and staff analytics

All job routes below require staff Bearer. These routes operate across active and archived listings. The [public job representation](#jobs) gains `deleted_at` (datetime or null) and `status` (`active` or `archived`). Write fields and validation match the public job serializer. `status` and `deleted_at` are read-only.

| Method and path | Query/body and response |
| --- | --- |
| `GET /api/admin/jobs/` | `page`, optional `search` (title/company substring), and `archive_state` (`all` default, `active`, `archived`). 200 pagination plus `summary`. Invalid archive state gives 400. |
| `POST /api/admin/jobs/` | Create with title, company, location, and description. 201 with active job record. 400 for invalid fields. |
| `GET /api/admin/jobs/{id}/` | 200 job including archived details, or 404 for missing ID. |
| `PUT /api/admin/jobs/{id}/`, `PATCH /api/admin/jobs/{id}/` | 200 updated listing. Can edit an archived listing. 400 invalid input and 404 for missing ID. |
| `DELETE /api/admin/jobs/{id}/` | 204 soft deletion. Idempotent on an archived record. 404 for missing ID. |
| `POST /api/admin/jobs/{id}/archive/` | Empty body. 200 job with `deleted_at` set and `status=archived`. Idempotent. |
| `POST /api/admin/jobs/{id}/restore/` | Empty body. 200 job with `deleted_at=null` and `status=active`. Idempotent. |

The `summary` is the staff aggregate analytics contract. It shows whole-platform listing, user, and application counts regardless of filters or page. `tracked_applications` includes archived applications. `registered_users` counts Django users regardless of staff or active state. There is no separate staff application-analytics route or staff read access to other owners' private data through this API.

```json
{
  "count": 0,
  "next": null,
  "previous": null,
  "results": [],
  "summary": {
    "active": 7,
    "archived": 2,
    "total": 9,
    "registered_users": 4,
    "tracked_applications": 12
  }
}
```

This is a representative successful response with filters matching no listings. **Write example:** `POST /api/admin/jobs/` with `{"title":"Platform Engineer","company":"Example Robotics","location":"Chicago, IL","description":"Maintain internal platform services."}` creates a visible listing.

## Service and discovery routes

| Method and path | Access and result |
| --- | --- |
| `GET /` | Public Django JSON message and index of API, admin, Swagger, and ReDoc paths. |
| `GET /api/health/` | Public 200 with `status: "healthy"` and a message. The view checks API liveness only. |
| `GET /api/` | Bearer-required DRF router index linking jobs, applications, and documents. |
| `GET /api/admin/` | Bearer-required DRF router index linking the administrative jobs list. The linked list itself requires staff. |
| `GET /swagger/`, `GET /redoc/` | Public API schema UI. |
| `/admin/` | Django Administration web interface using Django session authentication. See [administrator provisioning](OPERATIONS.md#administrator-provisioning). |
