# Reelio

Reelio is a local-first video production platform. In Phase 1 you can create
and reopen local projects, import media, and inspect its metadata in the React app.

## Prerequisites

- Node.js 22.13+ or 24+ with npm
- Python 3.12+
- [uv](https://docs.astral.sh/uv/getting-started/installation/) on your PATH
- [FFprobe](https://ffmpeg.org/download.html) 6.1+ with the `fd` protocol for media imports.
  Most FFmpeg packages include it. Verify the installation with `ffprobe -protocols`.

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

Defaults work without a `.env` file. To configure the combined
launcher, copy [`.env.example`](.env.example) to `.env` at the repository
root and set the values you need. If you start the services separately,
set the corresponding environment variables in both shells as needed.

| Variable | Default | Purpose |
| --- | --- | --- |
| `UVICORN_PORT` | `8000` | FastAPI port and the Vite proxy's destination port |
| `REELIO_WEB_PORT` | `5173` | Vite development server port |
| `REELIO_PROJECTS_DIR` | `data/projects` | Root for all project data. Relative paths are relative to the repository root. |
| `REELIO_FFPROBE` | `ffprobe` | FFprobe executable name on PATH or absolute path to the executable |

Vite supplies the same-origin API proxy in development and local preview.
A standalone static host for the built frontend would need to route
`/api` to the backend.

## Projects and media

Enter a name and select **Create project**, or use **Open project** to
load an existing one. Choose a file with **Media file** and select
**Import media**. The project view shows the type, duration, dimensions,
frame rate, codecs, and audio availability reported by FFprobe. Fields
that do not apply or that FFprobe cannot determine are displayed as a dash.

Reelio copies each file into the project's media directory and keeps your
original file intact. Project data lives in `data/projects/<project-id>/`
by default. Each project has a `project.json` file and a `media/` directory
after its first import. Keep the project document and media directory
together when backing up a project.

Imports are limited to 1 GiB per file. Reelio accepts supported MP4/MOV,
Matroska/WebM, WAV, MP3, FLAC, Ogg, and still JPEG, PNG, WebP, BMP, or TIFF
inputs. Codec coverage depends on the FFprobe build. If FFprobe is
unavailable, the health check and project creation and loading still work.

## Project API

| Method | Endpoint | Behavior |
| --- | --- | --- |
| POST | `/api/projects` | Create a project from JSON with a `name` and optional `settings`. Defaults are 1920 × 1080 at 30 fps. |
| GET | `/api/projects` | List project summaries, most recently modified first. |
| GET | `/api/projects/{project_id}` | Load a project's settings, assets, and timeline. |
| POST | `/api/projects/{project_id}/assets?filename=clip.mp4` | Import raw file bytes sent with `Content-Type: application/octet-stream`. Returns the new asset's metadata. |
| GET | `/api/projects/{project_id}/timeline` | Read the versioned timeline. New projects start with zero tracks. |

Project identifiers are UUIDs. The API returns `404` for an unknown project,
`422` for invalid input or media, `413` for excess upload size, and `503`
when FFprobe is unavailable.

## Checks

Run these from the repository root.

```sh
npm run lint
npm test
npm run build
```

The frontend uses ESLint and Vitest. The backend uses Ruff for linting and
format checks, and Pytest for the core and API. The frontend build also runs
the TypeScript compiler. Install FFprobe and FFmpeg to run the full media
integration tests. FFmpeg generates a tiny test video and is only used
by the tests in this phase.

## Repository layout

```text
frontend/   React app, shadcn/ui components, and frontend tooling
backend/    FastAPI API, reelio_core models and storage, and Python tests
renderer/   Planned local renderer boundary
docs/       Architecture and technology plan
scripts/    Combined local development launcher
```

See the [architecture plan](docs/architecture.md) for the planned editing
engine, agent integration, and rendering approach.
