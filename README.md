# SquareOne Job Search and Application Tracking Platform

SquareOne combines a public job board with a private workspace for tracking applications, organizing documents, and planning follow-ups. Job seekers can save a listing directly from SquareOne or record an opportunity they found elsewhere. Staff maintain the shared listings and can see overall platform counts. This is the completed SquareOne Fall 2026 internship application. The repository supports local development and controlled demonstrations. Public deployment requires the work described under [production considerations](docs/OPERATIONS.md#production-deployment).

## Contents

- [Features](#features)
- [Technology stack](#technology-stack)
- [Architecture](#architecture)
- [Prerequisites](#prerequisites)
- [Quick start](#quick-start)
- [Environment configuration](#environment-configuration)
- [Testing](#testing)
- [Historical verification](#historical-verification)
- [Documentation index](#documentation-index)
- [Known limitations and future development](#known-limitations-and-future-development)

## Features

| Area | Implemented behavior |
| --- | --- |
| Job Search and Job Details | Browse active SquareOne listings, search by keyword and location, open listing details, and save a job to the tracker after signing in. The public API paginates listings and the browser filters the fetched results. |
| Career Discovery | The public job-discovery experience uses SquareOne listings. The interface identifies advanced discovery filters as planned. |
| Application Tracker | Switch between Kanban and List views, search and filter by status, change status from the board, and create manual entries for external opportunities. Duplicate checks warn about similar or linked applications, including archived entries. Users can proceed with an intentional duplicate. |
| Application Details | Maintain notes, application date, external URL, work arrangement, employment type, and location. View creation, status changes, archive and restore events. Attach supporting documents and manage individual or bulk reminder enablement. |
| Application archive | Archive without deleting records or their history. Choose whether reminders continue or pause, and choose whether to enable reminders when restoring. Permanent application deletion is available separately. |
| Account and Profile | Register with a username and password, optionally provide an email, and manage pending and verified email addresses. Password recovery uses verified ownership. A successful password reset invalidates previous JWT sessions. |
| Document Library | Upload, rename, categorize, attach, detach, preview PDFs, and download private documents. The library accepts PDF, DOCX, and DOC files. Upload and retrieval require configured S3 storage. |
| Personal analytics | Review tracked, active, and archived totals and charts for status, application dates, work arrangement, employment type, locations, job titles, and companies. |
| Notification preferences and timezone | Control optional resume and reminder emails. Initialize a timezone from the browser or explicitly select a timezone in Profile. Schedule reminders with an optional local time, with a 9:00 AM default for date-only email schedules. |
| Scheduled email reminders | An optional worker sends eligible reminders using verified email and the saved preferences. Delivery requires explicit worker enablement and persistent activation. In-app reminders work locally. |
| Admin Dashboard | Staff can search, create, edit, archive, and restore job listings. Aggregate cards show active, archived, and total listings, registered users, and tracked applications. |
| Responsive interfaces | Job discovery, the tracker, Profile, documents, and staff workflows adapt to smaller displays. The historical baseline below identifies the browser and viewport sizes verified. |

## Technology stack

| Technology | Responsibility |
| --- | --- |
| React 19, TypeScript, Vite | Browser UI, client routing, typed API calls, development server, and static production build. |
| Recharts | Personal application analytics charts. |
| Python 3.11, Django 5.0.1, Django REST Framework 3.14.0 | Domain models, migrations, authorization, REST serialization, administrative tools, and management commands. |
| Simple JWT 5.3.1 | Bearer access tokens, rotated refresh tokens, and refresh blacklisting. |
| PostgreSQL 15 | Durable application data, transactional account changes, and concurrent reminder claims. |
| Docker and Compose | Local services and an optional worker profile. The frontend image uses Node.js 20. |
| Boto3, S3, SES v2 | Private document objects and signed downloads in S3, and transactional email via SES v2. |

## Architecture

```mermaid
flowchart LR
    Browser["Web browser"] --> React["React frontend"]
    React --> API["Django REST API"]
    API --> DB[("PostgreSQL")]
    API --> S3["AWS S3"]
    Browser -->|"Presigned document download"| S3
    API -->|"Request-triggered email"| SES["AWS SES v2"]
    Worker["Optional reminder worker"] --> DB
    Worker -->|"Scheduled reminders"| SES
```

React renders the interface in the browser and calls Django for data and authorization. PostgreSQL stores records, schedules, and document metadata. S3 stores file contents. Django authorizes access before signing a short-lived download URL. The API sends verification, recovery, and optional resume messages in the request process. The separate worker reads due schedules and uses PostgreSQL to coordinate delivery. See [Architecture](docs/ARCHITECTURE.md).

## Prerequisites

- Git, Docker Engine or Docker Desktop, and the Docker Compose plugin. Your development account needs access to Docker. Building fresh images requires access to the base images and dependency registries.
- A browser and available host ports `5173`, `8000`, and `5432`. The browser and Docker host are assumed to be the same machine in this guide.
- Optional S3 bucket and credentials for the Document Library. Optional SES configuration for external email, including a verified sender, permitted and reachable recipients, and separate SES API credentials. Local development can use the Django console backend. AWS CLI is optional.

## Quick start

1. Clone and enter the repository.

   ```bash
   git clone https://github.com/Bilal-del/AtSquareOne-SDE-Fall-2026.git
   cd AtSquareOne-SDE-Fall-2026
   cp .env.example .env
   chmod 600 .env
   ```

2. In the private `.env`, clear the illustrative bucket name with `AWS_DOCUMENT_BUCKET=` for a local-only setup. Leave the AWS credentials blank, `EMAIL_BACKEND=` for console delivery, and `REMINDER_WORKER_ENABLED=false`. Alternatively, set `EMAIL_BACKEND=api.email_service.DisabledEmailBackend` to suppress email. Use the checked-in Compose settings locally. They include a development signing key, sample database credentials, debug mode, and published ports. Keep this environment private and do not reuse its credentials.

3. Validate Compose without printing resolved secrets, build the images, and start the three ordinary services.

   ```bash
   docker compose config --quiet
   docker compose build backend frontend
   docker compose up -d db backend frontend
   docker compose exec -T backend python manage.py migrate
   docker compose ps
   ```

   PostgreSQL initializes its named volume the first time it starts. Compose waits for database health before starting Django. Django migrations create the schema, including the delivery tables. They leave reminder activation to the operator.

4. Open [the frontend](http://localhost:5173), or check the API with `curl --fail http://localhost:8000/api/health/`. Browse [Swagger](http://localhost:8000/swagger/) or [ReDoc](http://localhost:8000/redoc/) alongside the [API reference](docs/API_REFERENCE.md). The health response confirms the API process can respond. A fresh database needs staff-created listings before Job Search has results.

5. Use Register to create an ordinary account, then log in. Leave email blank for a basic local session. With console email, requested security links appear in backend logs. Treat those logs as sensitive and use links privately.

6. For staff workflows, follow [administrator provisioning](docs/OPERATIONS.md#administrator-provisioning). The SquareOne dashboard is at `http://localhost:5173/admin/jobs`. Django Administration is at `http://localhost:8000/admin/`.

7. Stop and resume while retaining the database volume.

   ```bash
   docker compose stop frontend backend db
   docker compose up -d db backend frontend
   ```

   See [Docker Compose operations](docs/OPERATIONS.md#docker-compose-operations) for image and configuration changes.

## Environment configuration

Use [`.env.example`](.env.example) as a template. The root `.env` supplies Compose interpolation. Compose passes only variables wired into each service. Host shell values can override interpolation from that file.

| Scope | Variables | Development behavior |
| --- | --- | --- |
| Database | `DATABASE_NAME`, `DATABASE_USER`, `DATABASE_PASSWORD`, `DATABASE_HOST`, `DATABASE_PORT` | Django reads process settings. Compose supplies its own development values and connects to `db:5432`. PostgreSQL itself uses `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD`. |
| Django and browser security | `SECRET_KEY`, `DEBUG`, `ALLOWED_HOSTS`, `FRONTEND_ORIGINS`, `AUTH_COOKIE_SECURE` | Development Compose hardcodes the first three for the API. Django defaults the origins and secure-cookie behavior. To override these settings in Compose, wire them into the service environment explicitly in a deployment configuration. `DEBUG` expects the exact string `True` to enable it. |
| Browser API origin | `VITE_API_BASE_URL` | Compose sets it to `http://localhost:8000`. The client appends `/api` when needed and aligns loopback hostnames. Set it for the target origin at frontend build time. |
| Private S3 storage | `AWS_REGION`, `AWS_DOCUMENT_BUCKET`, `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN` | Optional and wired into the API. Boto3 uses its S3 credential chain. Region defaults to `us-east-2`. |
| Email delivery and links | `EMAIL_BACKEND`, `EMAIL_FROM_ADDRESS`, `EMAIL_FROM_NAME`, `FRONTEND_BASE_URL` | Optional. Blank backend selects console under debug and disabled delivery otherwise. The debug frontend origin defaults to `http://localhost:5173`. |
| SES API | `AWS_SES_REGION`, `AWS_SES_ACCESS_KEY_ID`, `AWS_SES_SECRET_ACCESS_KEY`, `AWS_SES_DEMO_RECIPIENT_ONLY` | Required region and explicit credentials when selecting SES, with demonstration recipient restriction defaulting to `true`. |
| Reminder worker | `REMINDER_WORKER_ENABLED`, `REMINDER_WORKER_POLL_SECONDS`, `REMINDER_WORKER_CATCHUP_DAYS` | Passed to the profiled service. Defaults are disabled, 60 seconds, and seven days. The `reminders` profile and an activation record are separate controls. |

See [AWS setup](docs/AWS_SETUP.md) and [reminder worker operations](docs/OPERATIONS.md#reminder-worker-operations) before enabling either external integration.

## Testing

Run from the repository root with the development services running. Django creates a separate PostgreSQL test database. Its database role needs permission to create the test database. Use an isolated development project when experimenting with test infrastructure. Frontend tests mock API interactions in jsdom.

```bash
docker compose exec -T backend python manage.py test api
docker compose exec -T backend python manage.py check
docker compose exec -T backend python manage.py makemigrations --check --dry-run
docker compose --profile reminders config --quiet
docker compose exec -T frontend npm test
docker compose exec -T frontend npm run test:typecheck
docker compose exec -T frontend npm run lint
docker compose exec -T frontend npm run build
```

The frontend test script includes test TypeScript checking. The production build checks application TypeScript with `tsc -b` and writes Vite output to `frontend/dist/`. See [frontend testing](frontend/TESTING.md) for watch and coverage commands and the browser-testing boundary. For a focused PostgreSQL multi-connection run, use the actual transaction test classes:

```bash
docker compose exec -T backend python manage.py test \
  api.test_account_email.AccountEmailConcurrencyTests \
  api.test_password_recovery.RecoveryConcurrencyTests \
  api.test_notification_preferences.NotificationPreferencesConcurrencyTests \
  api.test_timezone_scheduling.TimezoneConcurrencyTests \
  api.test_reminder_delivery.ReminderClaimConcurrencyTests \
  api.test_rate_limit_maintenance.RateLimitMaintenanceConcurrencyTests
```

## Historical verification

These results were recorded during Milestones 9A and 9B before the documentation milestone.

| Verification | Recorded result |
| --- | --- |
| Complete backend on PostgreSQL | 278 passed |
| PostgreSQL multi-connection suite | 34 passed |
| Complete frontend, two consecutive runs | 137 passed in each run |
| Targeted suites | 92 backend and 57 frontend passed |
| Complete backend and frontend combined | 415 passed. Focused counts overlap with the complete suites. |
| Static and build checks | TypeScript, lint, standard production build, and Django system checks passed. No migration drift. Compose validation passed. |
| Fresh PostgreSQL initialization | Migrations applied through `api.0015`. |
| Integrated Chromium testing | Passed at 1440 × 1000, 900 × 900, and 390 × 844, with zero uncaught page errors. |

Chromium coverage included authentication, job search, applications, reminders, archives, analytics, documents, Profile, password recovery, staff administration, authorization, and responsive interfaces.

Milestone 9A recorded SES acceptance and inbox receipt for five controlled messages: a smoke test, verification, recovery, resume upload confirmation, and a scheduled reminder. It also verified actual S3 uploads, rejection of reused security links and pre-reset passwords and JWT sessions, resume preference suppression, and confirmation mail without an attachment or presigned S3 link. The isolated worker delivered one reminder and the next cycle produced no duplicate. The ordinary activation cutoff was preserved, ordinary reminders were left unprocessed, and isolated test resources were cleaned up.

Milestone 9B addressed recovery and verification credential races, preserved links after uncertain email outcomes, reduced recovery timing exposure in demonstration mode, and added a final resume-notification eligibility check. Stabilization also covered the analytics range limit, intermittent frontend tests, and generated build output permissions. The [architecture guide](docs/ARCHITECTURE.md) explains the resulting behavior, and [Operations](docs/OPERATIONS.md#troubleshooting) covers build output troubleshooting.

## Documentation index

| Guide | Use it to |
| --- | --- |
| [Architecture](docs/ARCHITECTURE.md) | Understand models, permissions, email ownership, analytics, and the reminder lifecycle before changing the application. |
| [AWS setup](docs/AWS_SETUP.md) | Configure private S3 and restricted SES access, validate an isolated integration, and diagnose provider failures. |
| [Operations](docs/OPERATIONS.md) | Run and maintain services, provision staff, prepare a demonstration, and operate the worker intentionally. |
| [API reference](docs/API_REFERENCE.md) | Find routes, permissions, payloads, response contracts, and examples. |

The repository also contains the earlier Milestone 6 storage notes and Milestone 8 QA handoff. Use the guides above for current setup and the final verification baseline.

## Known limitations and future development

The deployment uses development servers and a small role model based on Django staff and superuser flags. The SES demonstration uses a temporary identity and tightly limited recipients. Request-triggered email is synchronous, database cleanup is manual, and the reminder ledger has no long-term retention policy. See the [architecture limitations](docs/ARCHITECTURE.md#limitations-and-extension-points) and [production considerations](docs/OPERATIONS.md#production-deployment).

Future work could include organization-managed hosting and email, asynchronous transactional delivery, monitoring and alerting, finer-grained roles, employer-managed listings, and additional application-management workflows. AI scraping and aggregation were deliberately excluded from the internship scope.
