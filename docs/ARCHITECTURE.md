# SquareOne architecture

Start with the [README](../README.md) for local setup. Use the [API reference](API_REFERENCE.md) for HTTP contracts and [Operations](OPERATIONS.md) for service and maintenance procedures.

## Contents

- [System architecture](#system-architecture)
- [Repository map](#repository-map)
- [Data model](#data-model)
- [Authentication and authorization](#authentication-and-authorization)
- [Jobs and applications](#jobs-and-applications)
- [Document storage](#document-storage)
- [Email ownership and verification](#email-ownership-and-verification)
- [Password recovery](#password-recovery)
- [Email service and outcomes](#email-service-and-outcomes)
- [Analytics](#analytics)
- [Timezone and reminder scheduling](#timezone-and-reminder-scheduling)
- [Reminder delivery worker](#reminder-delivery-worker)
- [Limitations and extension points](#limitations-and-extension-points)

## System architecture

```mermaid
flowchart LR
    subgraph Client["Browser"]
        UI["React routes and components"]
        Auth["Auth context and Axios client"]
        UI --> Auth
    end
    subgraph Compose["Development Docker Compose"]
        Vite["frontend · Vite · 5173"]
        API["backend · Django and DRF · 8000"]
        DB[("db · PostgreSQL · db_data")]
        Worker["reminder-worker · reminders profile"]
        API -->|"ORM transactions"| DB
        Worker -->|"Schedule query and delivery ledger"| DB
    end
    Vite -->|"Development assets"| UI
    Auth -->|"REST, bearer token, auth cookies"| API
    API -->|"Upload, delete, sign GET"| S3["Private S3 bucket"]
    UI -->|"Time-limited object GET"| S3
    API -->|"Verification, recovery, resume confirmation"| SES["SES v2"]
    Worker -->|"Scheduled reminder email"| SES
```

The frontend is a browser application. Vite serves it during development, and the production build generates static assets. Django owns validation, authorization, persistence, and email composition. It communicates with PostgreSQL over the Compose network. The browser uses the published API port, so a Docker service hostname such as `backend` is unsuitable as the browser's API origin.

Document bytes travel from browser to API to S3 on upload. Downloads use a signed S3 URL that Django issues after an ownership check. Request-triggered email runs in the API process. Reminder delivery runs on its own schedule, shares the backend code and database, and has no HTTP listener. Starting and stopping the API and the worker are independent operational decisions.

## Repository map

| Location | Responsibility |
| --- | --- |
| [docker-compose.yml](../docker-compose.yml), [backend/Dockerfile](../backend/Dockerfile), [frontend/Dockerfile](../frontend/Dockerfile) | Service graph, development runtime, build inputs, and persistence. |
| [backend/config/](../backend/config/) | Django settings, URL root, admin and schema mounting, WSGI and ASGI entry points. |
| [backend/api/](../backend/api/) | `models.py` and `migrations/` define persistence. `urls.py`, `auth_urls.py`, `views.py`, `serializers.py`, and specific account views define the HTTP boundary. |
| [backend/api/auth_serializers.py](../backend/api/auth_serializers.py), [backend/api/auth_views.py](../backend/api/auth_views.py), [backend/api/permissions.py](../backend/api/permissions.py) | Registration, token handling, login serialization, and staff-only job writes. |
| [backend/api/account_email.py](../backend/api/account_email.py), [backend/api/password_recovery.py](../backend/api/password_recovery.py), [backend/api/email_service.py](../backend/api/email_service.py), [backend/api/email_backends.py](../backend/api/email_backends.py) | Account lifecycle transitions, message templates under `templates/email/`, and transport behavior. |
| [backend/api/reminder_scheduling.py](../backend/api/reminder_scheduling.py), [backend/api/reminder_delivery.py](../backend/api/reminder_delivery.py), [management commands](../backend/api/management/commands/) | Wall-clock conversion, delivery state machine, worker entry point, and rate-limit cleanup. |
| [frontend/src/main.tsx](../frontend/src/main.tsx), [frontend/src/App.tsx](../frontend/src/App.tsx) | Rendering entry point and route/access mapping. The guards in `auth/` handle user state and navigation. |
| [frontend/src/pages/](../frontend/src/pages/), [frontend/src/components/](../frontend/src/components/), [frontend/src/api/](../frontend/src/api/) | Public Job Search and Job Details, Tracker, Profile and security pages, Document Library, staff dashboard, shared dialogs and charts, and typed Axios calls. |
| [backend/api/](../backend/api/), [frontend/src/test/](../frontend/src/test/), [frontend/vitest.config.ts](../frontend/vitest.config.ts) | Django tests live alongside the API modules. Frontend tests are colocated with code and share setup and fixtures. PostgreSQL transaction tests use separate connections for race cases. |

## Data model

```mermaid
erDiagram
    USER ||--o| ACCOUNT_EMAIL : owns
    USER ||--o| NOTIFICATION_PREFERENCES : configures
    USER ||--o{ APPLICATION : tracks
    USER ||--o{ DOCUMENT : stores
    JOB o|--o{ APPLICATION : supplies_snapshot
    APPLICATION ||--o{ APPLICATION_ACTIVITY : records
    APPLICATION ||--o{ APPLICATION_REMINDER : schedules
    APPLICATION ||--o{ APPLICATION_DOCUMENT : attaches
    DOCUMENT ||--o{ APPLICATION_DOCUMENT : links
    APPLICATION_REMINDER ||--o{ REMINDER_DELIVERY : attempts
    REMINDER_DELIVERY_ACTIVATION {
        smallint id PK
        datetime activated_at
    }
    EMAIL_ACTION_LIMIT {
        string key PK
        datetime expires_at
        int attempts
    }
```

| Model | Persistence rules |
| --- | --- |
| Django `User` | Username and password hash with `is_active`, `is_staff`, and `is_superuser`. Built-in `User.email` is legacy contact data. |
| `AccountEmail` | Optional one-to-one state for pending and verified email, a unique verification digest, expiry, request timing, and ownership revision. A conditional unique index on `Lower(verified_email)` allows only one verified owner per address and permits multiple unverified requests. Recovery is stored here through a unique nullable `reset_selector` and `reset_requested_at`. |
| `Job` | Public listing data. Setting `deleted_at` archives the listing. A hard deletion via the ORM clears the nullable `Application.job` relationship using `SET_NULL`. |
| `Application` | Required owner, optional job, title and company snapshot, source, status, personal fields, and `archived_at`. Status is constrained at the database level. Duplicates are allowed. |
| `ApplicationActivity` | Child of an application with event type, timestamp, and optional previous/new status. Ordered by creation time and ID. |
| `Document`, `ApplicationDocument` | User-owned file metadata with a unique `s3_object_key`. The join table permits each application/document pair once. The API checks both owners when attaching, and the model exposes a same-owner validation rule. |
| `ApplicationReminder` | Application-owned title, original local due date and time, note, enablement, UTC instant, calculation timezone, DST adjustment, and revision. Database constraints tie nullable scheduling fields to the unscheduled state and a positive revision to the scheduled state. |
| `NotificationPreferences` | One row per user, created on registration or obtained on demand. Both optional email choices default to enabled. Stores timezone, source, revision, and timestamps for reminder opt-in and account reactivation. |
| `EmailActionLimit` | Standalone HMAC-derived bucket key, expiry and attempt count. The row stores no user FK or raw address. Fixed windows reset at expiry under a row lock. |
| `ReminderDelivery` | Child of a reminder with one row per reminder, schedule revision, and simulation flag. Stores eligibility and ownership snapshots, claim timing, attempt count, outcome, and retry/acceptance timestamps. |
| `ReminderDeliveryActivation` | Standalone singleton with `id=1` and `activated_at`. It exists only after explicit activation. |

Deleting a user through Django cascades to their applications, activity, reminders and their delivery rows, attachments, document metadata, account email, and notification preferences. Deleting an application removes links while leaving library documents available. Django's ORM deletion collector applies these relationships to database rows. The Document Library deletion endpoint is the application path that explicitly deletes S3 objects.

Migrations preserve earlier data where possible. `0003`–`0005` establish required application ownership, `0006` normalizes status values, and `0007`–`0010` extend the application domain, reminders, documents, and job archive support. `0011` copies valid legacy addresses as pending without sending mail. `0012`–`0014` add recovery, notification settings, and timezone scheduling. `0015` creates the delivery ledger and activation table, initializes ownership timing for verified addresses, and installs the PostgreSQL trigger that records reactivation when `auth_user.is_active` changes from false to true.

## Authentication and authorization

1. Registration validates the unique username, matching passwords, and Django password rules. It creates an ordinary user and optionally stores a normalized pending email and requests verification. Registration returns account identity. The frontend then presents login.
2. Login returns a 10-minute access JWT in JSON and sets the seven-day `squareone_refresh` cookie. The React client keeps the access token in memory and attaches it as a bearer credential. The refresh cookie is HttpOnly, path-scoped to `/api/auth/`, SameSite Lax, and Secure according to `AUTH_COOKIE_SECURE`. The CSRF cookie is readable by the frontend and uses the same secure setting.
3. Registration, login, refresh, logout, and all password-recovery POSTs require the CSRF cookie plus the corresponding header. React restores its session on load by refreshing and fetching the current user. The API client shares one in-flight refresh within the page and retries a failed request once on 401. Refresh rotates the cookie and blacklists the old refresh token. Logout blacklists a presented usable refresh and clears the cookie. A previously issued access JWT can remain usable until expiry if the password and account state remain valid.
4. Access tokens carry a password-hash-derived revocation claim. The project extends Simple JWT refresh validation to check the same claim and recheck the blacklist under a user lock. Login and refresh use that lock as well, so a request racing a password reset can only issue a session consistent with the password state it observes. Password reset invalidates both types of previously issued JWT across sessions.

Frontend protected routes cover the Tracker, Profile and Document Library, and the staff guard covers `/admin/jobs`. Clients can call the API directly, so Django independently enforces authentication, access level, and queryset ownership. Applications and documents are fetched by owner, and nested activity, attachment, and reminder operations resolve the owned parent. A staff token still sees only its own application and document resources through those endpoints. The public jobs view reserves writes for staff, and the administrative jobs view requires staff on all operations.

| Principal or interface | Access |
| --- | --- |
| Anonymous visitor | Public job listings and details, public authentication and security workflows, and health/schema pages. |
| Ordinary user | Own applications, analytics, documents, reminders, and Profile settings. |
| Django staff user | SquareOne Admin Dashboard and administrative job API access through `is_staff`. Django Administration login also requires an active staff account, with model actions subject to Django permissions. |
| Django superuser | All model permissions for an active superuser. `createsuperuser` assigns staff as well. |
| Django Administration | Backend `/admin/` uses Django's session login and built-in User and Group administration. No SquareOne domain models are registered in `api/admin.py`. |

## Jobs and applications

Public Job Search fetches paginated active listings and filters keyword against title, company, and description. Location matches separately. The frontend calls this public experience Career Discovery. Staff use database search on title and company and can filter by archive state. Archiving hides a listing from public lists and details and blocks new linked applications. Existing applications retain their link and captured title and company. Restoring the listing clears its archive timestamp.

A linked application sets `source=squareone` and snapshots title and company when created. The original job link and these snapshot fields are immutable via application updates. A manual application supplies its own title and company, stores `source=manual`, and can edit the identity fields. Both paths support optional personal fields. Status starts at `saved`, and any supported status can follow any other. The choices are `saved`, `applied`, `interviewing`, `offered`, `accepted`, `rejected`, `withdrawn`, and `closed`.

Duplicate lookup compares a linked job ID or title and company after trimming, collapsing whitespace, and case folding. It checks active and archived applications owned by the caller. It is advisory. Tracker creates a timeline event on creation, actual status changes, archive and restore. General edits and reminder changes do not add timeline events.

Application archiving sets `archived_at`, leaves records accessible in the archive, and keeps reminders enabled unless the user chooses to pause them. Restore clears `archived_at` and applies the requested bulk reminder control. Individual reminder dates, notes, and enablement remain independently editable. The next-reminder summary displays the first enabled reminder ordered by due date, time, and ID, including overdue reminders.

## Document storage

1. The API accepts multipart upload and checks the file is nonempty and at most 10 MiB. It validates file extension and structure: PDF signature, DOC compound-file signature, or required DOCX ZIP entries. It sanitizes names and derives MIME type from the validated format. The validator is a format check and provides no malware scanning.
2. The API uploads under `users/{owner_id}/{random_hex}.{ext}` with SSE-S3 encryption, then persists metadata. If the database write fails, it attempts a compensating S3 deletion. A failed compensation can leave an orphan.
3. Owner-checked access signs a `GetObject` URL for 300 seconds with response content headers. PDF supports inline viewing. Other formats are returned as attachments. Anyone holding an unexpired URL may use it subject to S3 and signing credentials, so keep links private.
4. Renaming or recategorizing changes only metadata. Deletion calls S3 first. If S3 reports failure the API returns 503 and retains the metadata and links. If S3 succeeds but the database delete fails, metadata can outlive the object. Detaching removes a join row and leaves the object intact.
5. A new upload categorized `resume` registers an on-commit email callback. It looks up an active owner, the verified address, and enabled preferences, then rechecks address and ownership revision and current eligibility after composing the message. A small window remains between the final check and dispatch. Failure leaves the uploaded document intact. The message gives the filename and a link to the protected library, with no attachment or presigned URL.

See [AWS setup](AWS_SETUP.md#private-s3-document-storage) for the object policy and [Operations](OPERATIONS.md#synthetic-data-cleanup) before deleting a test user.

## Email ownership and verification

Optional registration email and addresses submitted through Profile start as pending. Adding requires an empty email state. Changing or removing requires the current password. Until a replacement is confirmed, the previous verified owner remains eligible for recovery and notifications. Confirmed replacement advances the ownership revision and starts a new ownership period. Cancel clears only the pending change. Remove clears pending and verified state and any legacy contact email.

A verification request stores a SHA-256 digest of a random URL-safe token with a 24-hour lifetime. The request commits before sending. A generated message opens the frontend verification screen using a fragment, and the user explicitly confirms through a POST. Merely opening the page leaves the credential unconsumed. Signed-in confirmation from a different account is rejected. Reissuing after the 60-second cooldown replaces the digest. Confirmation locks the user row, rechecks the active account and current token, and consumes the digest on success. PostgreSQL's case-insensitive uniqueness constraint arbitrates simultaneous ownership claims between accounts.

```mermaid
sequenceDiagram
    actor User
    participant UI as React
    participant API as Django
    participant DB as PostgreSQL
    participant Mail as Email backend
    User->>UI: Register or request verification
    UI->>API: Submit request
    API->>DB: Lock account, store pending address and digest, commit
    API->>Mail: Submit verification message
    alt Confirmed rejection
        API->>DB: Clear matching digest only
    else Accepted or acceptance uncertain
        API-->>UI: Pending verification state
    end
    User->>UI: Open message and confirm explicitly
    UI->>API: POST verification credential
    API->>DB: Lock user, recheck digest and expiry, claim address
    DB-->>API: Commit ownership and consume credential
    API-->>UI: Verified result
```

## Password recovery

Only the current verified owner of the normalized email can receive a recovery message, provided the account is active and has a usable password. For valid email input the response is generic, including unknown or ineligible addresses and recipient/account throttles. The source-wide limit can return 429. Database-backed budgets apply by source, recipient and account, and the account has a one-minute issuance cooldown. Validate and confirm have independent source budgets. The backend skips ownership-dependent work for non-deliverable addresses in SES demonstration mode. Synchronous delivery and branching can still produce response timing differences.

The token is a Django-signed credential bound to the user's password hash, verified address, ownership revision, request selector, and issuance timestamp. Only the latest accepted issuance state is stored. Existing requests can survive an unverified replacement or a regular login. A successful email ownership replacement, removal, password change, or newer issued recovery request prevents reuse of the former credential. Expiry is exactly one hour after issuance. Validation checks the link without consuming it. Confirm locks the user, rechecks current ownership and token, validates the new password, then atomically updates the password and clears both the selector and pending email verification. The verified email is preserved. This prevents a pending replacement issued before recovery from gaining ownership afterward. The response clears the browser refresh cookie and requires a fresh login.

```mermaid
sequenceDiagram
    participant UI as React
    participant API as Django
    participant DB as PostgreSQL
    participant Mail as Email backend
    UI->>API: Request reset with email and CSRF
    opt Eligible and within limits
        API->>DB: Lock user, save new selector and timestamp, commit
        API->>Mail: Submit recovery message
        opt Confirmed rejection
            API->>DB: Clear matching selector only
        end
    end
    API-->>UI: Generic received result
    UI->>API: Validate selector and credential with CSRF
    API-->>UI: Validation result without consumption
    UI->>API: Confirm with matching new passwords and CSRF
    API->>DB: Lock, recheck, change password and clear pending state
    API-->>UI: Reset result and expired refresh cookie
```

Recovery detects conflicting authenticated browser identities using bearer and refresh credentials. Sharing the user lock with verification, login, and refresh serializes those transitions. The password-derived claim revokes existing JWTs even though reset does not insert a blacklist row for every session.

## Email service and outcomes

`email_service.py` builds multipart plain-text and HTML messages for verification, password recovery, resume upload confirmation, and scheduled application reminders. Action URLs must use the configured frontend origin, with HTTP allowed only for debug loopback URLs. Console and in-memory backends are local development options. The Django test runner uses in-memory delivery. Disabled delivery explicitly rejects sends. SES is an opt-in Boto3 transport using SES v2 `SendEmail` with Raw MIME and one SDK attempt. See [SES backend behavior](AWS_SETUP.md#ses-backend-behavior).

| Outcome | Meaning and security credential handling |
| --- | --- |
| Accepted | The backend acknowledged the message. The original link remains valid under its existing expiry and single-use rules. SES acceptance alone establishes no inbox receipt. |
| Confirmed temporary rejection | The transport could not establish a connection or received a retryable throttling rejection. Verification and recovery clear only the matching credential. The worker has separate retry rules. |
| Confirmed permanent rejection | Configuration, validation, permissions, or a known nonretryable provider response prevented acceptance. Verification and recovery clear only the matching credential. Local message preparation errors in the confirmed rejection set have the same effect. |
| Uncertain acceptance | A response may have been lost or lacked a usable SES acceptance identifier. The original credential and its expiry remain available. |

Credentials are committed before sending. Cleanup after a confirmed failure locks the user and matches the digest or selector that was sent, so an older failed request cannot revoke a newer one. Security messages are never automatically resent, and a newer issue replaces the older credential. The three request-triggered workflows perform delivery synchronously, which keeps operational dependencies small and allows immediate known-outcome handling at the cost of request latency. Resume confirmation runs after commit but can still extend the HTTP request.

## Analytics

Personal analytics begin with the caller's application queryset. The API filters by one or more statuses, archive state, and a date preset or custom date interval. Date boundaries are inclusive in Django's calendar timezone, UTC. Account reminder timezones do not affect them. Presets end on the current UTC date. Custom intervals must be ordered and contain at most 3,660 calendar days, including both endpoints.

Summary and distribution charts count application records by `created_at`. Counts for tracked, active, and archived use the resulting set. Status and enumerated categories include zero values, and the work arrangement and employment type charts include an unspecified category. Location, job title, and company normalize whitespace and case and group beyond the top ten into Other. The over-time chart independently groups by non-null `applied_date`. It can therefore differ from the summary at the same date bounds. All-time charts use the earliest and latest matching application dates. Zero-count buckets fill the interval.

| Inclusive time-series span | Bucket |
| --- | --- |
| Up to 30 days | Daily |
| 31–90 days | Weekly, starting Monday |
| 91–3,660 days | Monthly |
| More than 3,660 days with end year minus start year below 120 | Yearly |
| Longer all-time histories | Centennial |

Recharts renders the personal distributions and series in the Tracker. Staff analytics are the summary on the administrative jobs list. It counts active/archived/total listings, all registered users, and all tracked application records, including archived records. These are global totals independent of that list's search, page, and archive filters. There is no separate per-user staff analytics feed.

## Timezone and reminder scheduling

The frontend detects the device timezone when logged in and initializes the account once. If discovery is unavailable or the identifier is rejected, the API can initialize a UTC fallback. Profile supports a manual IANA selection or an explicit return to the browser-detected timezone. Browser travel alone does not change an initialized preference. The API canonicalizes installed zone aliases and saves the source and a monotonic revision.

Reminders keep the entered `due_date` and nullable `due_time`, plus `scheduled_email_at` in UTC, the calculation timezone, and the schedule revision. Date-only schedules use local 09:00. A spring-forward gap advances by the actual transition size and a fall-back overlap selects the earlier instant. For example, 02:30 on the spring transition in America/Chicago resolves to 03:30 on a one-hour gap. A repeated 01:30 in autumn resolves to the daylight-time occurrence. The UI previews the schedule and can display it in the current account timezone.

Keeping scheduled times, the default UI choice, preserves the absolute instant and schedule revision. A Chicago reminder originally set at 09:00 can then display as 10:00 in New York while keeping the stored local entry and UTC instant. Explicitly keeping local times recalculates eligible future schedules from their original entry and advances their revisions. The API requires a policy when a different timezone affects future schedules. It uses optimistic timezone revisions to detect stale updates, excludes schedules with an actual delivery row, and rejects recalculation if it would make a future reminder due now or overdue. This also applies to future disabled reminders eligible for recalculation. Early legacy rows with no timezone schedule can be initialized in a first reliable timezone only if their calculated time is in the future. Overdue legacy rows remain in-app.

Changing a due date or time, or explicitly rescheduling without changing the input, starts a new revision. Changing a title or note leaves the revision intact. Re-enabling a reminder starts a new eligibility period without replacing the schedule. The worker ignores reminders that became due before enablement, opt-in, verification, the current address ownership period, or account reactivation. An explicit backdated schedule stays visible in-app. Archive alone does not disqualify a reminder. Pausing it, disabling it in bulk, or opting out removes eligibility.

## Reminder delivery worker

The worker uses a separate process because reminders must become due even when no browser is open or API request is running. PostgreSQL coordinates work across processes and preserves claims and retries across restarts. The default poll delay is 60 seconds after a cycle. One cycle considers up to 50 expired claims, 50 retry candidates, and 50 initial candidates, in that order. New work is ordered by due instant then ID. Processing requires migrated PostgreSQL, explicit enablement, SES configuration, and an activation record. Isolated in-memory test simulations use a distinct `simulated` ledger namespace and omit the activation cutoff.

### Selection and claims

- The worker considers an inclusive interval from the later of `activated_at` and `now - catchup` through `now`. The catch-up limit defaults to seven days and applies to original scheduled times, including retries. Processing restarts never advance the activation cutoff.
- The reminder must be enabled and scheduled and belong to an active user with a verified address and enabled reminder emails. Its schedule must be at or after the latest applicable eligibility timestamp: schedule set time, individual enablement, initial verified ownership, start of current ownership, notification opt-in, and reactivation. A pending replacement leaves the verified address unchanged. A successful replacement can disqualify earlier scheduled work.
- The worker locks the reminder row, skips busy rows during claim selection, and establishes a durable delivery identity for `(reminder, schedule_revision, simulated)`. It records the scheduled instant, current ownership revision, current eligibility start, and a two-minute claim with a unique UUID. Retries replace the claim on the same ledger row and increment `attempt_count`.
- A second short transaction checks the same schedule and eligibility snapshots and claims the dispatch boundary once by setting `dispatch_started_at`. It commits before invoking the provider, so lifecycle writes need not wait on an AWS request. Changes committed after that last check can race with dispatch. The provider call cannot be rolled back.

### Outcomes and shutdown

```mermaid
flowchart TD
    Due["Eligible due schedule with no ledger row"] --> Claim["Claimed with two-minute lease"]
    Claim -->|"Eligibility changed or window elapsed"| Cancel["Invalidated or expired"]
    Claim -->|"Current claim marked dispatching"| Send["Provider call outside database locks"]
    Claim -->|"Lease expires without finalized result"| Unknown["Uncertain, terminal"]
    Send -->|"Matching live claim and accepted"| Accepted["Accepted, terminal"]
    Send -->|"Confirmed permanent failure"| Permanent["Permanent failure, terminal"]
    Send -->|"Ambiguous result or abandoned claim"| Unknown
    Send -->|"Confirmed temporary failure"| Verify{"Still eligible with attempts left?"}
    Verify -->|"Yes"| Retry["Retry after 1, 5, or 15 minutes"]
    Verify -->|"No attempts remain"| Exhausted["Exhausted, terminal"]
    Verify -->|"Eligibility changed or window elapsed"| Cancel
    Retry -->|"Due and same eligibility snapshot"| Claim
    Retry -->|"Eligibility changed or window elapsed"| Cancel
```

Finalization only updates a claimed row with the matching UUID, a live lease, and a recorded dispatch start. A confirmed temporary failure can schedule three retries at 1, 5, and 15 minutes after successive failures. The worker revalidates the original identity and eligibility before retrying, so interruptions in opt-in, schedule replacement, and verified address changes can invalidate the retry instead of redirecting delivery. If the original schedule aged out, the row becomes expired. Terminal records suppress future processing of that identity. Explicit rescheduling can create new eligible work under a different revision.

A lease expiry with no recorded outcome becomes `uncertain` with failure class `abandoned`, even when dispatch was never recorded. A late worker cannot finalize a reclaimed or terminal row. Permanent failures and ambiguous outcomes are terminal without automatic retries. This policy favors duplicate prevention over eventual delivery after a crash, timeout, or provider acceptance followed by a failed database write. It cannot guarantee exactly-once inbox delivery.

For normal polling, SIGTERM and SIGINT request a graceful stop. The worker finishes an in-progress attempt and stops taking new work. Compose allows 45 seconds before forced shutdown. Polling recovers from database errors on a later cycle. The one-cycle command reports a database error and exits. On restart the worker reads the same cutoff, retries, and ledger using the current catch-up window. See [worker operations](OPERATIONS.md#reminder-worker-operations).

## Limitations and extension points

- Public job search and the Tracker collect paginated API results for local UI processing. Large installations should revisit result bounds, backend search, and load testing. Job discovery currently uses database listings. External sourcing, advanced discovery filters, and AI-assisted aggregation are future work.
- Scheduled reminder claims protect the ledger but cannot make an external provider call transactional. Request-triggered sends remain synchronous. Asynchronous transactional email would need durable intent, credential revision checks, and explicit ambiguous-outcome handling.
- Generic recovery responses and demo short-circuiting reduce leakage. Residual timing differences remain. Resume confirmation checks immediately before dispatch and still has a small race window.
- The app uses Django's limited staff/superuser model. Employer roles and employer-managed listings would need new authorization and ownership rules.
- Long-term delivery ledger retention and automatic database maintenance remain open. Production deployment also needs organization-managed AWS, monitoring, backups, network security, and supervised processes. See [Operations](OPERATIONS.md#production-deployment).
