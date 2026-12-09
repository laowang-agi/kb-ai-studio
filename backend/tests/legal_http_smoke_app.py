"""Minimal real-HTTP app used to smoke-test auth and legal routes in isolation."""

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.deps import require_sensitive_consent
from app.api.routers.auth import router as auth_router


app = FastAPI()
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://127.0.0.1:8666"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.include_router(auth_router)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/api/smoke/sensitive")
def sensitive_gate(request: Request) -> dict[str, str]:
    return {"user_id": require_sensitive_consent(request)}
