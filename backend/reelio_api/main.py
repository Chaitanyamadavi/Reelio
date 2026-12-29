from contextlib import asynccontextmanager
from os import getenv
from time import monotonic
from typing import Literal

from anyio import to_thread
from fastapi import FastAPI, Request
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from reelio_core.errors import ProjectError
from reelio_gateway.registry import isolated_key
from reelio_gateway.service import Gateway

from .audio import catalog as audio_catalog
from .audio import router as audio_router
from .automation import automation
from .automation import router as automation_router
from .battle import router as battle_router
from .camera import catalog as camera_catalog
from .camera import router as camera_router
from .camera import tracker
from .clipping import analyses, batches
from .clipping import catalog as clipping_catalog
from .clipping import router as clipping_router
from .clipping_uploads import router as clipping_uploads
from .diagnostics import router as diagnostics_router
from .director import catalog as director_catalog
from .director import director
from .director import router as director_router
from .editing import get_export_jobs
from .editing import router as editing_router
from .generation import router as generation_router
from .models import router as models_router
from .motion import catalog as motion_catalog
from .motion import router as motion_router
from .projects import get_project_store, handle_project_error, router
from .scene import captures
from .scene import catalog as scene_catalog
from .scene import router as scene_router
from .security import LocalBoundary
from .skills import router as skills_router
from .template_library import router as library_router
from .typography import catalog as typography_catalog
from .typography import router as typography_router
from .typography import transcriptions
from .visual import catalog as visual_catalog
from .visual import router as visual_router
from .visual import segmenter
from .workflows import create_scheduler
from .workflows import router as workflows_router


@asynccontextmanager
async def lifespan(_app: FastAPI):
    get_store = _app.dependency_overrides.get(get_project_store, get_project_store)
    projects = get_store()
    with projects.lease(), isolated_key() as master_key:
        await to_thread.run_sync(projects.sweep_temporary)
        _app.state.gateway = await to_thread.run_sync(
            lambda: Gateway(
                projects,
                transcriptions,
                get_export_jobs().ffmpeg,
                master_key=master_key,
            )
        )
        _app.state.workflows = await to_thread.run_sync(
            create_scheduler,
            projects,
            get_export_jobs(),
            _app.state.gateway,
            _app,
            director,
        )
        try:
            yield
        finally:
            await to_thread.run_sync(_app.state.workflows.shutdown)
            await to_thread.run_sync(automation.shutdown)
            await to_thread.run_sync(director.shutdown)
            await to_thread.run_sync(analyses.shutdown)
            await to_thread.run_sync(batches.shutdown)
            await to_thread.run_sync(captures.shutdown)
            await to_thread.run_sync(tracker.shutdown)
            await to_thread.run_sync(segmenter.shutdown)
            await to_thread.run_sync(transcriptions.shutdown)
            await to_thread.run_sync(get_export_jobs().shutdown)


app = FastAPI(title="Reelio API", docs_url=None, redoc_url=None, lifespan=lifespan)
app.include_router(router)
app.include_router(workflows_router)
app.include_router(models_router)
app.include_router(generation_router)
app.include_router(battle_router)
app.include_router(automation_router)
app.include_router(diagnostics_router)
app.include_router(editing_router)
app.include_router(audio_router)
app.include_router(audio_catalog)
app.include_router(camera_router)
app.include_router(camera_catalog)
app.include_router(visual_router)
app.include_router(visual_catalog)
app.include_router(skills_router)
app.include_router(clipping_router)
app.include_router(clipping_catalog)
app.include_router(library_router)
app.include_router(clipping_uploads)
app.include_router(director_router)
app.include_router(director_catalog)
app.include_router(scene_router)
app.include_router(scene_catalog)
app.include_router(typography_router)
app.include_router(typography_catalog)
app.include_router(motion_router)
app.include_router(motion_catalog)
app.add_exception_handler(ProjectError, handle_project_error)


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/api/health")
async def health() -> HealthResponse:
    return HealthResponse()


@app.get("/api/agent")
def agent_status(request: Request) -> dict[str, bool]:
    last_activity = getattr(request.app.state, "mcp_activity", float("-inf"))
    return {"recent_activity": monotonic() - last_activity < 60}


app.add_middleware(LocalBoundary)

frontend = getenv("REELIO_FRONTEND_DIR")
if frontend:
    app.mount("/", StaticFiles(directory=frontend, html=True), name="editor")
