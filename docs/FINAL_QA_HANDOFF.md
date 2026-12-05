# Milestone 8 QA and handoff

> **Historical milestone record.** This handoff describes testing and follow-up items as of November 23, 2026. See the [final verification baseline](../README.md#historical-verification), [current test commands](../README.md#testing), and [Operations](OPERATIONS.md) for the completed application.

Date: November 23, 2026
Branch: `feature/week9-advanced-features`

## Scope and outcome

Milestone 8 performed targeted integration, responsive-browser, authorization, security, accessibility, and documentation review across the completed Milestones 1–7. No new product scope was introduced.

Two production UI defects were confirmed and fixed:

- Document Library dialogs were rendered with a static `open` attribute instead of the native modal API. Upload, edit, and delete dialogs now use `showModal()`, receive modal focus behavior, support the native cancel event, and display operation errors inside the active dialog rather than behind it. Focused frontend tests were added for the modal and validation behavior.
- The global `320px` body minimum width included the vertical scrollbar at a 320px viewport, producing a 15px horizontal overflow. The unnecessary minimum was removed and the public Job Details page was retested at 320, 375, 768, and 1280 pixels with no document-level overflow.

## Real browser integration completed

The VS Code built-in Agent Browser was used against the running Django/PostgreSQL application, not mocked API fixtures, for these checks:

- Public job listing and details loaded and survived reload.
- Anonymous administrative API requests returned `401`.
- Ordinary authenticated administrative API requests returned `403`; the Admin navigation item was absent and `/admin/jobs` redirected away.
- Registration ignored an attempted `is_staff=true` field and created a nonstaff account.
- Valid and invalid registration, login, session restoration after reload, logout, and protected-route redirection worked.
- Saving a public job as an application worked; duplicate detection appeared on a second attempt.
- Kanban/List switching, search, status change, status persistence, application editing, details, activity history, reminder validation, and reminder creation worked.
- Manual application required-field validation, creation, archive confirmation cancellation, archive, restore, and corresponding activity history worked.
- Document Library empty state and upload validation worked. After the dialog fix, initial focus was inside the modal, validation feedback was inside the modal, and the cancel event dismissed it.
- Public Job Details, Application Tracker, and Document Library were checked at approximately 320, 375, 768, and 1280 pixels without document-level horizontal overflow. At 320 pixels, the existing navigation scrolls within its own container rather than widening the page.
- The original SquareOne logo and dark-green/white branding remained intact.

The project owner had already completed real Milestone 7 staff dashboard CRUD verification before this pass. A usable staff browser session was not available during this Milestone 8 run, so the owner-confirmed dashboard workflow was not misreported as a new browser result.

## Security and data-integrity review

No critical authorization or data-integrity defect was found.

- Access tokens are held in browser memory; refresh tokens use an HttpOnly, path-scoped cookie.
- Refresh rotation and blacklisting are enabled; registration/login/refresh/logout apply CSRF protection.
- Application and document querysets enforce owner boundaries.
- Administrative API operations enforce Django `is_staff` on the backend.
- Job archival preserves the database record, application foreign keys, and application snapshots; public querysets exclude archived jobs.
- Private document access and attachment operations validate ownership. Upload validation covers allowed extensions, content types, and file size.
- S3 objects remain private and are accessed with short-lived presigned URLs.
- A filename/content-pattern scan found no committed private key or embedded AWS access key. The tracked `.env.example` contains placeholders only, and `.env` is ignored.

Deployment hardening remains required outside the demo environment: unique managed secrets, HTTPS, `DEBUG=False`, explicit hosts/origins, secure cookies, production application servers, backup/recovery, monitoring, and least-privilege IAM.

## Automated verification status

Before Milestone 8, the owner reported the full backend suite, frontend suite, ESLint, and production build passing for Milestone 7. This pass could not invoke Docker from the agent execution environment, and host Node/Django dependencies were unavailable. Therefore, the post-fix frontend suite, lint, and build are **not claimed as passed** here.

Static checks completed in this pass:

- `git diff --check`
- Python bytecode compilation for backend application/configuration modules
- Tracked filename and secret-pattern scan

## Test-data disposition

- Synthetic applications and their related reminder/activity records created during browser QA were deleted through their authenticated owner API after verification.
- No S3 object was uploaded, and no private user document was accessed.
- Two synthetic nonstaff accounts created for authentication checks remained when the milestone ended.
- No existing staff permissions, legitimate jobs, AWS buckets, or IAM configuration were changed.

## Follow-up recorded at the time

The handoff requested a rerun of the frontend tests, lint, and production build after the dialog change. A live AWS upload, preview or download, and deletion round trip was left for a later milestone. The [final verification baseline](../README.md#historical-verification) records the subsequent stabilization and AWS results. See the [current AWS verification procedure](AWS_SETUP.md#safe-verification) for future isolated checks.
