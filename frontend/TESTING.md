# Frontend testing

The component and interaction suite uses Vitest, React Testing Library,
`user-event`, and jsdom. Mocked API calls keep these tests independent of the
development database and AWS.

## Docker Compose

Start the frontend service using the [project quick start](../README.md#quick-start).
Run the checks from the repository root with that service running:

```bash
docker compose exec -T frontend npm test
docker compose exec -T frontend npm run test:typecheck
docker compose exec -T frontend npm run test:coverage
docker compose exec -T frontend npm run lint
docker compose exec -T frontend npm run build
```

`npm test` includes test type checking. The standalone `test:typecheck` command
is available when you only need to verify test TypeScript. Coverage produces text
output and an HTML report under `frontend/coverage/`. The build runs application
type checking and writes Vite's output to `frontend/dist/`. See
[Operations](../docs/OPERATIONS.md#troubleshooting) if the build cannot write there.

For interactive development, run `docker compose exec frontend npm run test:watch`.

## Browser testing boundary

Playwright is outside the frontend dependency list and Compose image.
Use a separate browser environment and isolated Django/PostgreSQL data for
authenticated full-stack browser tests. Distinguish mocked browser checks from
full-stack integration results. The [historical verification baseline](../README.md#historical-verification)
records the Chromium run and viewport sizes used during the final milestones.
