from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

from reelio_core.errors import ProjectError

from .editing import router as editing_router
from .motion import catalog as motion_catalog
from .motion import router as motion_router
from .projects import handle_project_error, router
from .typography import catalog as typography_catalog
from .typography import router as typography_router

app = FastAPI(title="Reelio API", docs_url=None, redoc_url=None)
app.include_router(router)
app.include_router(editing_router)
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
