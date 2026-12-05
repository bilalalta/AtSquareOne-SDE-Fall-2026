# SquareOne frontend

The React and TypeScript frontend serves the public Job Search and Job Details pages, the private Application Tracker and Document Library, account settings, and staff job administration. Vite serves the development app and builds static assets for deployment.

- Follow the [project quick start](../README.md#quick-start) to run the frontend and its Django API and PostgreSQL dependencies through Docker Compose. The development frontend is at `http://localhost:5173`.
- See [environment configuration](../README.md#environment-configuration) for `VITE_API_BASE_URL` and [testing](TESTING.md) for unit tests, coverage, linting, and the production build.
- Start with [src/App.tsx](src/App.tsx) for routing, [src/pages/](src/pages/) for screens, and [src/api/](src/api/) for API clients. The [architecture guide](../docs/ARCHITECTURE.md#repository-map) maps the rest of the application.
