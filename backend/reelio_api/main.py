from typing import Literal

from fastapi import FastAPI
from pydantic import BaseModel

app = FastAPI(title="Reelio API")


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"


@app.get("/api/health")
async def health() -> HealthResponse:
    return HealthResponse()
