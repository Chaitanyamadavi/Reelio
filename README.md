# Reelio

Reelio is a local-first video production platform. Phase 0 provides a React
app that shows the connection status of its local FastAPI backend.

## Prerequisites

- Node.js 22.13+ or 24+ with npm
- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH

Install the JavaScript and Python dependencies from the repository root.

```sh
npm ci
uv sync --project backend --locked
```

The repository includes `package-lock.json` and `backend/uv.lock` for
reproducible installs. uv creates and manages `backend/.venv`.

## Local development

```sh
npm run dev
```

Open [Reelio](http://127.0.0.1:5173). The app checks
`GET /api/health` through the Vite proxy and shows whether it can reach
FastAPI. The backend is available directly at
[http://127.0.0.1:8000/api/health](http://127.0.0.1:8000/api/health) and
serves its [OpenAPI schema](http://127.0.0.1:8000/openapi.json).

Both services bind to `127.0.0.1` and reload as you edit. Use
`Ctrl+C` to stop them. To run them independently, use `npm run dev:api`
and `npm run dev:web` in separate terminals.

Defaults work without a `.env` file. To change ports for the combined
launcher, copy [`.env.example`](.env.example) to `.env` at the repository
root and set the values you need. If you start the services separately,
set the corresponding environment variables in both shells as needed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `UVICORN_PORT` | `8000` | FastAPI port and the Vite proxy's destination port |
| `REELIO_WEB_PORT` | `5173` | Vite development server port |

Vite supplies the same-origin API proxy in development and local preview.
A standalone static host for the built frontend would need to route
`/api` to the backend.

## Checks

Run these from the repository root.

```sh
npm run lint
npm test
npm run build
```

The frontend uses ESLint and Vitest. The backend uses Ruff for linting and
format checks, and Pytest for API tests. The frontend build also runs the
TypeScript compiler.

## Repository layout

```text
frontend/   React app, shadcn/ui components, and frontend tooling
backend/    FastAPI app, Python dependencies, and API tests
renderer/   Planned local renderer boundary
docs/       Architecture and technology plan
scripts/    Combined local development launcher
```

See the [architecture plan](docs/architecture.md) for the planned editing
engine, agent integration, and rendering approach.
