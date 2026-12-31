"""Rules for separating browser SPA navigations from legacy unprefixed APIs."""

from urllib.parse import unquote


def should_block_frontend_fallback(full_path: str) -> bool:
    normalized = unquote(str(full_path or "")).replace("\\", "/").lstrip("/")
    segments = [segment for segment in normalized.split("/") if segment]
    if any(segment in {".", ".."} for segment in segments):
        return True
    if normalized == "downloads" or normalized.startswith("downloads/"):
        return True
    return normalized.startswith("subtitle/fonts/")


def should_serve_spa_navigation(*, method: str, path: str, accept: str) -> bool:
    if str(method or "").upper() != "GET":
        return False

    normalized_path = str(path or "").rstrip("/") or "/"
    if normalized_path != "/tasks" and not normalized_path.startswith("/tasks/"):
        return False

    return "text/html" in str(accept or "").lower()
