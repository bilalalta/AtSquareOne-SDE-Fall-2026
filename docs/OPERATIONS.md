# Operations

Use the [README quick start](../README.md#quick-start) for the first checkout. Run the Compose commands below from the repository root unless indicated otherwise. Administration, migrations, cleanup, and delivery commands target the environment selected by Compose. Confirm the target before running a write command.

## Contents

- [Docker Compose operations](#docker-compose-operations)
- [Database persistence and migrations](#database-persistence-and-migrations)
- [Administrator provisioning](#administrator-provisioning)
- [Demonstration preparation](#demonstration-preparation)
- [Synthetic data cleanup](#synthetic-data-cleanup)
- [Reminder worker operations](#reminder-worker-operations)
- [Activation and delivery ledger preservation](#activation-and-delivery-ledger-preservation)
- [Database maintenance](#database-maintenance)
- [Troubleshooting](#troubleshooting)
- [Production deployment](#production-deployment)

## Docker Compose operations

The ordinary services are `db` (PostgreSQL, host port 5432), `backend` (Django, 8000), and `frontend` (Vite, 5173). Source is bind-mounted into `/app` in the API and frontend containers. The frontend dependency directory uses a separate anonymous volume. The optional `reminder-worker` is in the `reminders` profile, uses the backend image and read-only source bind mount, and publishes no port.

| Operation | Command and effect |
| --- | --- |
| Start ordinary services | `docker compose up -d db backend frontend` starts only the named services and their dependencies. |
| Status | `docker compose --profile reminders ps -a` shows running and stopped containers, including the worker. A database health check uses `pg_isready`. |
| Logs | `docker compose logs --tail=100 backend frontend db` gives recent output. Use `docker compose logs -f backend` for live events. Console email logs can contain security links and personal information. |
| Restart with the existing config | `docker compose restart backend` starts the same backend container again. Use it for process recovery when the container configuration is still correct. |
| Apply changed service environment | `docker compose up -d --no-deps --force-recreate backend` applies interpolated settings to a fresh container. A restart preserves the old environment. For worker changes, use the dedicated sequence below. |
| Rebuild after Python dependency or backend Dockerfile changes | `docker compose up -d --no-deps --build backend`. Rebuild the worker image when preparing the next worker restart. |
| Rebuild after frontend dependency or image changes | `docker compose build frontend`, then `docker compose up -d --no-deps --force-recreate --renew-anon-volumes frontend`. Renewing the frontend dependency volume lets Compose seed it from the rebuilt image. |
| Stop ordinary services | `docker compose stop frontend backend db`. If the worker is running, stop it first so it can finish before PostgreSQL stops. |
| Remove stopped development containers and network | `docker compose --profile reminders down` includes the worker in the teardown and preserves the named database volume. |
| Open Django shell | `docker compose exec backend python manage.py shell`. This shell can modify the current database. |
| Validate Compose safely | `docker compose --profile reminders config --quiet` checks the file without displaying expanded secrets. |

Changing bind-mounted source normally uses server reload. Dependency, Dockerfile, or service-environment changes require the appropriate rebuild or recreation. The root `.env` interpolates Compose variables supplied in the YAML. It does not override hardcoded service values and does not automatically inject every file entry. Keep expanded `docker compose config`, container environments, and raw logs private.

## Database persistence and migrations

PostgreSQL mounts the Compose named volume `db_data` at `/var/lib/postgresql/data`. Its initial `POSTGRES_*` settings are applied when the data directory is new. Changing them does not reconfigure an existing role or database. Starting backend services waits for database health, and the operator applies migrations explicitly.

```bash
docker compose exec -T backend python manage.py showmigrations api
docker compose exec -T backend python manage.py migrate --plan
```

**The following command writes schema and migration changes to the selected database.** Apply it for a fresh database or an approved upgrade.

```bash
docker compose exec -T backend python manage.py migrate
```

Plan backups before schema upgrades. A logical PostgreSQL backup contains private account and application state. Write it to a protected directory outside Git. The sample uses the development database name and user defined in Compose.

```bash
umask 077
backup_dir="$(mktemp -d)"
backup_file="$backup_dir/squareone-db.dump"
docker compose exec -T db pg_dump -U jobtracker -d jobtracker -Fc > "$backup_file"
```

Move the dump promptly to access-controlled backup storage and check that the dump command succeeded. Use secure durable storage for regular backups. Have a database administrator restore into an empty, isolated PostgreSQL instance with the expected database and role, with the worker disabled, and examine the restored schema and critical records before trusting the backup. The command below assumes an already running isolated Compose database with the same development service and database names, and the dump path set in the shell.

**This restores database contents. Run it only against the empty isolated target.**

```bash
docker compose exec -T db pg_restore -U jobtracker -d jobtracker \
  --no-owner --no-privileges --single-transaction < "$backup_file"
```

Database backups include reminder activation and ledger records and document metadata. S3 file contents and versions need their own backup and recovery plan. Before restoring a database and re-enabling delivery, reconcile changes after the backup, including any email the provider may already have accepted. The ledger in an older snapshot may omit those deliveries.

**Destructive:** `docker compose down -v` removes Compose volumes, including the database volume with users, permissions, job and application data, document metadata, and reminder activation and ledger records. External S3 objects can remain. Stop containers or use `down` without `-v` for ordinary maintenance.

## Administrator provisioning

### A. Create a Django superuser

**This creates a privileged account in the selected database.** Reserve it for administration and maintenance. The command prompts for account details.

```bash
docker compose exec backend python manage.py createsuperuser
```

An active superuser has all Django model permissions. Keep its credentials private and use a separate account for demonstrations that only require staff privileges. An email entered through Django's account tools is legacy contact data. Verified ownership is established through SquareOne's Profile workflow.

### B. Promote an existing account in the Django shell

Register a synthetic ordinary account through the frontend, then use the following in the intended environment. **This changes the selected user's privileges.**

```bash
docker compose exec backend python manage.py shell
```

```python
from django.contrib.auth import get_user_model

User = get_user_model()
user = User.objects.get(username="demo_admin")
user.is_staff = True
user.save(update_fields=["is_staff"])

print(user.is_staff)
print(user.is_superuser)
print(user.is_active)
```

For a previously ordinary active account, the expected output is:

```text
True
False
True
```

Use an exact synthetic username. Ask the promoted user to log out and back in so the frontend fetches updated identity state. Backend authorization evaluates the database user associated with the token.

### C. Promote an existing account in Django Administration

1. Sign in at `http://localhost:8000/admin/` with the maintenance superuser or an active staff administrator authorized to change users.
2. Under **Authentication and Authorization**, open **Users** and select the exact account.
3. In **Permissions**, enable **Staff status** and leave **Superuser status** unchecked for a demonstration staff account. Confirm the account is active, then save.

Django's built-in User model is registered by the Django authentication app. Opening and editing users requires the corresponding model permissions or superuser authority. Treat user-change privileges as highly trusted, since Django's user form includes the account permission flags. SquareOne's separate dashboard at `http://localhost:5173/admin/jobs` needs an active user with `is_staff=True`. It can manage jobs and show aggregate cards independently of Django model-admin permissions.

## Demonstration preparation

Prepare a synthetic ordinary job seeker, a separate staff account, and a maintenance superuser. Use realistic fictional jobs and application records, no private resumes, and a few application dates and statuses across the active and archived sets. A browser profile and an incognito window or second browser profile can keep ordinary and staff cookies separate. Verify browser origin and ports in advance.

1. In the ordinary session, search for a job, open its details, and save it to the Tracker.
2. Demonstrate Kanban and List views, change a status, then open Application Details and view the timeline. Show an external manual entry and a duplicate warning if prepared.
3. Add a reminder, review local scheduling, and demonstrate archive and restore controls. Show personal analytics with a date or status filter.
4. Show Profile, timezone, and notification preferences. Use the Document Library with preplanned synthetic files in a configured S3 environment.
5. In the staff session, open the Admin Dashboard, create or edit a synthetic listing, and demonstrate archiving and restoration. Show the aggregate cards.

Job discovery, accounts, analytics, in-app reminders and administration work locally. Document upload, preview and delete require S3. Console email can demonstrate the link flows privately from logs. Actual inbox delivery requires SES and an authorized recipient. A live scheduled reminder is a separate worker operation, so a regular demonstration can show scheduling without starting delivery.

## Synthetic data cleanup

Identify test accounts, test jobs, and their documents by exact known identifiers. Confirm the target environment and preserve legitimate users, listings, and administrative accounts. Clean up a synthetic library through the supported Document Library delete action before removing its owner, so the API can delete S3 objects while authorization and metadata are still available. A Django cascade deletes metadata and attachments only. If older objects or versions remain, review them with the authorized storage operator.

Deleting a synthetic user through Django deletes their applications, activity, reminders, delivery rows attached to those reminders, document metadata and join rows, preferences, and email ownership. It frees any verified address. Rate-limit buckets expire independently. Outstanding token rows may persist until expiration, with no usable account behind them. Use the standard expired-token cleanup described below. Removing users and applications reduces the Admin Dashboard counts. Archiving a listing moves it between active and archived counts and leaves total listings and application history intact. Assess linked records before any authorized hard deletion of a job.

## Reminder worker operations

### Configuration and read-only readiness

| Setting | Meaning |
| --- | --- |
| `REMINDER_WORKER_ENABLED=false` | Default. Normal command invocation exits disabled without scanning reminders. |
| `REMINDER_WORKER_POLL_SECONDS=60` | Delay after a cycle, allowed 1–3600 seconds. |
| `REMINDER_WORKER_CATCHUP_DAYS=7` | Maximum age of the original scheduled instant, allowed 1–30 days, inclusive at the bound. |
| `EMAIL_BACKEND=api.email_backends.SESV2EmailBackend` | The supported actual delivery backend. Valid SES settings and a usable frontend origin are required for real messages. |
| `PGCONNECT_TIMEOUT`, `PGOPTIONS` | The Compose worker config sets a five-second connection timeout and a 15-second PostgreSQL statement timeout. |
| Service `reminder-worker`, profile `reminders` | Opt-in container with a 45-second stop grace period. No restart policy is configured for the worker. |

The worker and API share email configuration through Compose. Stopping or disabling the worker only affects scheduled reminder delivery. Verification, recovery, and resume upload confirmation can still send when triggered in an SES-configured API. User preference switches and reminder enablement are per-account controls and do not start the worker or override deployment configuration. Actual eligibility also requires an active account, current verified ownership, continuous eligibility at the due instant, and a schedule within the activation and catch-up bounds. See [eligibility and claims](ARCHITECTURE.md#selection-and-claims).

With PostgreSQL already running, these one-off commands inspect options and database/configuration readiness. They leave the long-running worker stopped and send no email. Use `--no-deps` to avoid starting dependencies.

```bash
docker compose --profile reminders run --rm --no-deps -T reminder-worker \
  python manage.py process_reminder_emails --help
docker compose --profile reminders run --rm --no-deps -T reminder-worker \
  python manage.py process_reminder_emails --check
```

`--check` validates worker settings, PostgreSQL and migration readiness, and reports activation readiness. With an enabled worker configuration it requires the actual backend and validates local SES values. It does not authenticate to AWS or prove delivery. If preparing an enabled configuration while keeping the worker stopped, repeat the readiness check for the new settings before activation or startup. Read the resulting activation state privately.

### Simulation

`--once`, `--check`, and `--activate` are mutually exclusive. `--simulate` is supported with `--once` only when Django settings explicitly allow simulation and the in-memory backend is active. There is no environment toggle for this test setting. Use the implementation's isolated command test to exercise the simulated ledger and templates:

```bash
docker compose exec -T backend python manage.py test \
  api.test_reminder_delivery.ReminderCommandTests.test_simulated_command_uses_real_template_and_persists_isolated_result
```

Console email can demonstrate request-triggered templates. The worker cannot use it as actual delivery.

### Intentional activation and processing

1. Follow [AWS setup](AWS_SETUP.md#ses-identity-and-application-configuration). Confirm scope, recipient policy, database, worker configuration, migrations and expected due workload. Set `REMINDER_WORKER_ENABLED=true` in the private configuration for the intended environment, with the long-running worker still stopped, and run `--check` above.
2. Establish the cutoff only for an intentionally new deployment. **This command writes the initial cutoff to PostgreSQL and enables later processing of eligible post-cutoff work. It sends no email on its own.**

   ```bash
   docker compose --profile reminders run --rm --no-deps -T reminder-worker \
     python manage.py process_reminder_emails --activate
   ```

   On an existing deployment, use its stored cutoff. The command is idempotent and reports an existing record without advancing it.

3. Choose continuous processing or a controlled one-cycle run. **The next command starts a worker that can send actual email and update the delivery ledger.**

   ```bash
   docker compose --profile reminders up -d --no-deps reminder-worker
   ```

   **The alternative command below can send actual email and update the ledger for one bounded polling cycle.** Keep the long-running worker stopped if the goal is a controlled standalone check.

   ```bash
   docker compose --profile reminders run --rm --no-deps -T reminder-worker \
     python manage.py process_reminder_emails --once
   ```

4. Inspect status and logs. Provider acceptance and delivery ledger counts are processing evidence. Receipt must be checked separately.

   ```bash
   docker compose --profile reminders ps -a reminder-worker
   docker compose --profile reminders logs --tail=100 reminder-worker
   ```

5. Stop the worker gracefully. To keep delivery disabled on later starts, also set `REMINDER_WORKER_ENABLED=false` in the private configuration and leave the service stopped. A stopped old container retains its original environment. Avoid starting it with `docker compose start` if configuration has changed.

   ```bash
   docker compose --profile reminders stop reminder-worker
   ```

6. To resume, check the intended configuration and database again, with the existing cutoff and ledger. Recreate the worker to pick up configuration changes. **The following restart can send actual emails, including eligible catch-up work, and writes delivery state.**

   ```bash
   docker compose --profile reminders up -d --no-deps --force-recreate reminder-worker
   ```

The actual window starts at the later of the deployment's activation and the configured catch-up age. Future schedules that become due while the worker is stopped can be processed on restart if they remain eligible and within the window. One cycle is bounded, so a backlog can require several polling intervals. A schedule created in the past or a reminder enabled after its scheduled time generally stays in-app. Existing history before activation is intentionally excluded.

### Reading delivery outcomes

| Outcome | Operator interpretation |
| --- | --- |
| `accepted` | The backend acknowledged the attempt. Check the expected inbox or SES event telemetry for receipt. |
| `retry` | Confirmed temporary failure. The worker may retry after 1, 5 and 15 minutes across successive failures within the original delivery window. Inspect throttling or connection establishment. |
| `permanent_failure`, `exhausted` | A known nonretryable failure or attempt budget exhausted. Diagnose configuration or provider policy before scheduling new work. |
| `uncertain` | The provider outcome could not be established or a claim expired without finalization. Investigate privately. Recreating a schedule may send a second message if the earlier attempt reached SES. |
| `invalidated`, `expired` | The schedule or eligibility snapshot no longer matches, or the original scheduled instant fell outside the processing window. |

## Activation and delivery ledger preservation

The activation record is a deployment boundary. It prevents a first run from sending mail for historical reminders. The internship environment already has an activation record. Keep the existing environment's own cutoff through redeployments, restarts, and backup planning. Creating a new cutoff after an accidental loss would change the processing window. A database reset or divergent restore can also remove the ledger records that suppress already-processed identities.

Keep actual ledger records while their schedules can be eligible or their outcomes matter for investigation. An accepted or uncertain row prevents the same schedule revision from being taken as new work again. Deleting the row, restoring an older snapshot, or rescheduling can change this behavior. There is no automatic ledger prune command or agreed long-term retention policy. Review retention and recovery procedures before introducing either.

## Database maintenance

These commands are manual. No periodic maintenance scheduling is configured.

```bash
docker compose exec -T backend python manage.py prune_email_action_limits --dry-run
```

The dry run counts rows whose `expires_at` is at or before the command's start time. It does not lock or delete the rows. Counts can change during regular traffic.

**The following commands remove expired rows from the selected database.**

```bash
docker compose exec -T backend python manage.py prune_email_action_limits
docker compose exec -T backend python manage.py flushexpiredtokens
```

- `prune_email_action_limits` uses the same expiry boundary, in transactions of up to 1,000 locked rows. It skips buckets locked by concurrent requests and rechecks expiry before deleting. An in-use bucket that has been renewed survives. A repeated run safely picks up rows previously skipped or newly expired. Active budgets, account email credentials, and delivery records are preserved.
- `flushexpiredtokens` is Simple JWT's cleanup for outstanding tokens whose `expires_at` is at or before the command's reference time. Related expired blacklist rows are removed by cascade. Unexpired outstanding and blacklist records remain. Repeating it is safe. Preserve unexpired blacklist rows so a previously rotated or logged-out refresh token cannot regain use.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Services fail to start | Run `docker compose ps -a` and inspect the relevant service logs privately. Validate Compose quietly. Check whether published ports 5173, 8000, or 5432 are already in use. Another checkout can conflict through fixed names and ports. |
| Django cannot connect to PostgreSQL | Check database health and verify the backend targets `db:5432` inside Compose. Check persistent initialization and credentials without dumping the container environment. |
| Schema error or missing table | Run `showmigrations` and `migrate --plan`. Apply the checked-in migrations with an approved change window. Avoid deleting volumes or generating a new migration as a repair for unapplied history. |
| API unreachable from browser | Check `/api/health/` locally and inspect the browser request host. Use the same spelling of the loopback hostname for frontend and backend. Remote browser access needs a reachable API origin, explicit allowed hosts and origins, and appropriate proxy configuration. |
| Login, refresh, or recovery returns 403 or 401 | Check CSRF cookie and header, CORS credentials, cookie Secure/SameSite behavior, and host consistency. Clear stale browser session state by logging in again. A successful reset invalidates prior sessions. |
| Verification or reset link unavailable | Check whether it expired, was replaced, already used, or opened while signed in as another user. Recovery requires the currently verified email. For demo SES, check the allowed recipient. New issued requests replace older links. |
| Staff dashboard missing | Verify active staff status on the intended account and sign in again. Dashboard staff access and Django Administration permissions are distinct. |
| Upload or download fails | Check allowed format and 10 MiB cap, document ownership, S3 region and policy, and signed URL expiry. The API can issue a URL before an S3 authorization error becomes apparent on download. See [AWS troubleshooting](AWS_SETUP.md#troubleshooting). |
| No email arrives | Check backend selection and current preferences, the verified address, the link origin, and any sanitized SES outcome. An accepted request may still be delayed, filtered, or rejected after acceptance. |
| Worker exits disabled or refuses to start | Run `--check` and verify the worker service environment, migrations, backend selection and activation readiness. Worker flags passed to the ordinary API service are separate from the Compose worker configuration. |
| Reminder visible but no mail | Verify the UTC due instant, catch-up range, activation cutoff, enablement, verified ownership timeline, address replacement, active account, and notification opt-in. Check whether a ledger row already records the schedule revision or whether demo SES rejects the recipient. |
| Frontend build cannot write `dist/` | Inspect the bind-mounted output directory's ownership and permissions. Use a writable build location to verify the build, for example `docker compose exec -T frontend npm run build -- --outDir /tmp/squareone-dist`. Use a fresh local output path and repair the usual output directory through the appropriate owner. |

Compose may warn that the top-level `version` field is obsolete. Current Compose accepts the file with that warning. See [README testing](../README.md#testing) for automated checks and [historical results](../README.md#historical-verification).

## Production deployment

The checked-in Compose file uses development servers, debug mode, hardcoded development settings, bind-mounted source, and published PostgreSQL. Before public deployment:

- Serve built frontend assets and run Django behind an appropriate production application server and reverse proxy. Route SPA navigation to the frontend entry point and preserve API, static admin files, and trusted host routing. Ensure Django's static asset collection is part of the deployment.
- Inject a dedicated `SECRET_KEY` and unique PostgreSQL credentials securely. Set `DEBUG=False`, explicit `ALLOWED_HOSTS`, narrowly scoped `FRONTEND_ORIGINS` for CORS and CSRF, and `AUTH_COOKIE_SECURE=true`. Use HTTPS throughout the public interface and a cookie-compatible frontend and API topology. The checked-in Compose YAML requires deployment overrides for these settings.
- Expose only necessary ports. Restrict PostgreSQL to trusted networks. Configure the proxy to strip untrusted forwarding headers and establish a trusted client IP strategy before adapting rate limiting. Account email and recovery code use `REMOTE_ADDR`, which can aggregate unrelated users into the proxy's rate buckets when the proxy is the immediate client.
- Use isolated organization-managed AWS resources, least-privilege credentials, a verified official sending domain, and suitable SES access, monitoring, and bounce/complaint handling. See [AWS production transition](AWS_SETUP.md#production-transition).
- Back up PostgreSQL and object storage and rehearse restores. Preserve the worker cutoff and delivery ledger. Supervise the worker, provision graceful shutdown, and monitor liveness, delivery failures, and processing lag. Coordinate database and worker changes.
- Schedule approved database cleanup, protect sensitive logs, add service and provider alerts, maintain dependencies and base images, and review privileged accounts regularly. Run Django's deployment checks against the real deployment settings. Extend application roles explicitly if staff-only access becomes too broad.
