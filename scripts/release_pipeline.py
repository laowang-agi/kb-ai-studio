#!/usr/bin/env python3
"""Audited KB-AI product release automation.

The public product has one release log, but two delivery layers:

* online changes are deployed once and safely reloaded by browsers and desktop shells;
* native desktop changes additionally require a verified installer and electron-updater metadata.

This client deliberately uses the same administrator API as the release center so Codex/CI
actions remain visible in the append-only audit log.  Credentials are read from environment
variables and are never accepted in the release manifest.
"""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable


REPO_ROOT = Path(__file__).resolve().parents[1]
PRODUCT_RELEASE_DISPLAY_PREFIX = "kb-口播"
SEMVER_RE = re.compile(
    r"^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"
    r"(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?"
    r"(?:\+([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?$"
)

# Only files that are shipped inside the local Electron application require a new EXE.
# Backend/frontend files are remote and therefore belong to the online delivery layer.
NATIVE_DESKTOP_PREFIXES = (
    "desktop/src/",
    "desktop/publish_agent/",
    "desktop/scripts/",
    "backend/libs/social_upload/",
)
NATIVE_DESKTOP_FILES = {
    "desktop/package.json",
    "desktop/package-lock.json",
}
IGNORED_DESKTOP_PREFIXES = (
    "desktop/test/",
)
IGNORED_DESKTOP_FILES = {
    "desktop/README.md",
}


class ReleasePipelineError(RuntimeError):
    """A user-correctable release gate failure."""


def _run_git(*args: str, check: bool = True) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=REPO_ROOT,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    if check and completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "git command failed").strip()
        raise ReleasePipelineError(detail)
    return completed.stdout.strip()


def _normalized_repo_path(value: str) -> str:
    return str(value or "").strip().replace("\\", "/").lstrip("./")


def is_native_desktop_path(value: str) -> bool:
    """Return whether a changed path is bundled into the installed desktop shell."""

    path = _normalized_repo_path(value)
    if not path or path in IGNORED_DESKTOP_FILES:
        return False
    if any(path.startswith(prefix) for prefix in IGNORED_DESKTOP_PREFIXES):
        return False
    return path in NATIVE_DESKTOP_FILES or any(
        path.startswith(prefix) for prefix in NATIVE_DESKTOP_PREFIXES
    )


def classify_changed_paths(paths: Iterable[str]) -> dict[str, Any]:
    normalized = sorted({_normalized_repo_path(item) for item in paths if str(item).strip()})
    native = [item for item in normalized if is_native_desktop_path(item)]
    online = [item for item in normalized if item not in native]
    return {
        "changed_files": normalized,
        "native_desktop_files": native,
        "online_files": online,
        "contains_native_desktop_change": bool(native),
        "contains_online_change": bool(online),
    }


def changed_paths(base_ref: str, head_ref: str = "HEAD") -> list[str]:
    base = str(base_ref or "").strip()
    if not base:
        raise ReleasePipelineError("--base-ref is required for deterministic impact detection")
    output = _run_git("diff", "--name-only", "--diff-filter=ACMRTUXB", base, head_ref)
    return [line.strip() for line in output.splitlines() if line.strip()]


def current_head() -> str:
    return _run_git("rev-parse", "HEAD")


def assert_clean_worktree(*, allow_untracked: bool = False) -> None:
    args = ["status", "--porcelain=v1"]
    if allow_untracked:
        args.append("--untracked-files=no")
    dirty = _run_git(*args)
    if dirty:
        raise ReleasePipelineError(
            "release requires a clean worktree; commit/stash changes first:\n" + dirty
        )


def assert_head_is_pushed() -> str:
    upstream = _run_git("rev-parse", "--abbrev-ref", "--symbolic-full-name", "@{u}")
    local = current_head()
    remote = _run_git("rev-parse", "@{u}")
    if local != remote:
        raise ReleasePipelineError(
            f"HEAD {local[:12]} is not the pushed upstream {upstream} ({remote[:12]})"
        )
    return upstream


def _load_json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ReleasePipelineError(f"manifest does not exist: {path}") from exc
    except json.JSONDecodeError as exc:
        raise ReleasePipelineError(f"manifest is not valid JSON: {exc}") from exc
    if not isinstance(value, dict):
        raise ReleasePipelineError("release manifest root must be an object")
    return value


def _desktop_package_version() -> str:
    package = _load_json(REPO_ROOT / "desktop" / "package.json")
    return str(package.get("version") or "").strip()


def normalize_manifest(
    raw: dict[str, Any],
    *,
    impact: dict[str, Any],
    git_commit: str,
) -> tuple[dict[str, Any], dict[str, Any] | None]:
    """Validate a release manifest and split API draft/artifact payloads."""

    value = dict(raw)
    version = str(value.get("version") or "").strip()
    if not SEMVER_RE.fullmatch(version):
        raise ReleasePipelineError("manifest version must be complete semantic version, e.g. 1.6.0")
    title = str(value.get("title") or "").strip()
    if not title:
        raise ReleasePipelineError("manifest title is required")
    entries = value.get("entries")
    if not isinstance(entries, list) or not entries:
        raise ReleasePipelineError("manifest entries must contain at least one update-log item")
    for index, entry in enumerate(entries):
        if not isinstance(entry, dict) or not str(entry.get("title") or "").strip():
            raise ReleasePipelineError(f"manifest entries[{index}].title is required")

    contains_desktop = bool(value.get("contains_desktop_update"))
    desktop_signature_mode = str(value.pop("desktop_signature_mode", "authenticode") or "").strip().lower()
    if desktop_signature_mode not in {"authenticode", "detached_ed25519", "manual_unsigned"}:
        raise ReleasePipelineError(
            "desktop_signature_mode must be authenticode, detached_ed25519, or manual_unsigned"
        )
    if impact.get("contains_native_desktop_change") and not contains_desktop:
        changed = ", ".join(impact.get("native_desktop_files") or [])
        raise ReleasePipelineError(
            "native desktop files changed but contains_desktop_update is false: " + changed
        )

    artifact = value.pop("desktop_artifact", None)
    if contains_desktop and not isinstance(artifact, dict):
        raise ReleasePipelineError("desktop_artifact is required for a native desktop release")
    if not contains_desktop and artifact:
        raise ReleasePipelineError("desktop_artifact must be omitted for an online-only release")

    online_commit = str(value.get("online_commit") or git_commit).strip()
    if online_commit != git_commit:
        raise ReleasePipelineError(
            f"manifest online_commit {online_commit[:12]} does not match current HEAD {git_commit[:12]}"
        )

    display_version = f"{PRODUCT_RELEASE_DISPLAY_PREFIX}-{version.split('+', 1)[0]}"
    draft: dict[str, Any] = {
        "version": version,
        "display_version": display_version,
        "title": title,
        "summary": str(value.get("summary") or "").strip(),
        "channel": str(value.get("channel") or "stable").strip(),
        "update_policy": str(value.get("update_policy") or "optional").strip(),
        "min_supported_desktop_version": str(
            value.get("min_supported_desktop_version") or ""
        ).strip(),
        "force_after": str(value.get("force_after") or "").strip(),
        "force_scope": str(value.get("force_scope") or "local_features").strip(),
        "staging_percentage": int(value.get("staging_percentage", 100)),
        "online_commit": online_commit,
        "desktop_commit": str(value.get("desktop_commit") or (git_commit if contains_desktop else "")).strip(),
        "contains_desktop_update": contains_desktop,
        "entries": entries,
    }

    if not contains_desktop:
        return draft, None

    assert isinstance(artifact, dict)
    artifact_platform = str(artifact.get("platform") or "windows").strip().lower()
    artifact_architecture = str(artifact.get("architecture") or "x64").strip().lower()
    if desktop_signature_mode == "manual_unsigned":
        if (artifact_platform, artifact_architecture) != ("macos", "arm64"):
            raise ReleasePipelineError(
                "manual_unsigned desktop artifacts are supported only for macos/arm64"
            )
        if draft["update_policy"] == "required":
            raise ReleasePipelineError(
                "an unsigned manual macOS package cannot be a required update"
            )
        if any(
            str(artifact.get(field) or "").strip()
            for field in ("blockmap_path", "blockmap_url", "metadata_path", "metadata_url")
        ):
            raise ReleasePipelineError(
                "manual_unsigned macOS artifacts cannot register auto-update metadata"
            )
    elif artifact_platform == "macos":
        raise ReleasePipelineError(
            "macOS manual artifacts must use desktop_signature_mode manual_unsigned"
        )
    if draft["staging_percentage"] != 0:
        raise ReleasePipelineError(
            "automated native desktop releases must start at staging_percentage=0; "
            "raise rollout from the audited admin center after public smoke checks"
        )
    if draft["min_supported_desktop_version"]:
        raise ReleasePipelineError(
            "do not raise min_supported_desktop_version in the initial desktop publication; "
            "set it only after the 0% artifact smoke and staged rollout"
        )
    if desktop_signature_mode == "detached_ed25519" and draft["update_policy"] == "required":
        raise ReleasePipelineError(
            "an unsigned Windows package protected by detached Ed25519 cannot be a required update"
        )
    desktop_version = str(artifact.get("desktop_version") or "").strip()
    if not SEMVER_RE.fullmatch(desktop_version):
        raise ReleasePipelineError("desktop_artifact.desktop_version must be semantic version")
    package_version = _desktop_package_version()
    if desktop_version != package_version:
        raise ReleasePipelineError(
            f"desktop artifact version {desktop_version} does not match desktop/package.json {package_version}"
        )
    artifact_payload = {
        **artifact,
        "desktop_version": desktop_version,
        "desktop_commit": str(artifact.get("desktop_commit") or git_commit),
        "_desktop_signature_mode": desktop_signature_mode,
    }
    return draft, artifact_payload


@dataclass
class ReleaseApiClient:
    base_url: str
    username: str
    password: str
    automation_token: str = ""
    actor_type: str = "codex"

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )

    def request(
        self,
        method: str,
        path: str,
        payload: dict[str, Any] | None = None,
        *,
        timeout: float = 60,
    ) -> Any:
        url = urllib.parse.urljoin(self.base_url + "/", path.lstrip("/"))
        body = None if payload is None else json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers = {"Accept": "application/json", "User-Agent": "kb-release-pipeline/1"}
        if body is not None:
            headers["Content-Type"] = "application/json; charset=utf-8"
        if self.automation_token:
            headers["X-Release-Automation-Token"] = self.automation_token
        request = urllib.request.Request(url, data=body, method=method.upper(), headers=headers)
        try:
            with self.opener.open(request, timeout=timeout) as response:
                raw = response.read()
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                detail = json.loads(raw.decode("utf-8")).get("detail")
            except (UnicodeDecodeError, json.JSONDecodeError, AttributeError):
                detail = raw.decode("utf-8", errors="replace")
            raise ReleasePipelineError(f"{method.upper()} {path} failed ({exc.code}): {detail}") from exc
        except urllib.error.URLError as exc:
            raise ReleasePipelineError(f"cannot reach release API {self.base_url}: {exc.reason}") from exc
        if not raw:
            return None
        try:
            return json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ReleasePipelineError(f"{method.upper()} {path} returned invalid JSON") from exc

    def login(self) -> None:
        if not self.username or not self.password:
            raise ReleasePipelineError(
                "KB_RELEASE_ADMIN_USERNAME and KB_RELEASE_ADMIN_PASSWORD are required"
            )
        session = self.request(
            "POST",
            "/api/auth/login",
            {"username": self.username, "password": self.password},
        )
        role = str((session or {}).get("user", {}).get("role") or "")
        if role != "admin":
            raise ReleasePipelineError("release automation account is not an administrator")

    def action_payload(
        self,
        reason: str,
        approve_unsigned_desktop_version: str = "",
    ) -> dict[str, str]:
        return {
            "actor_type": self.actor_type,
            "reason": reason,
            "approve_unsigned_desktop_version": approve_unsigned_desktop_version,
        }


def _client(args: argparse.Namespace) -> ReleaseApiClient:
    client = ReleaseApiClient(
        base_url=args.base_url,
        username=os.getenv("KB_RELEASE_ADMIN_USERNAME", ""),
        password=os.getenv("KB_RELEASE_ADMIN_PASSWORD", ""),
        automation_token=os.getenv("KB_RELEASE_AUTOMATION_TOKEN", ""),
        actor_type=args.actor_type,
    )
    client.login()
    return client


def wait_for_task(
    client: ReleaseApiClient,
    task_id: str,
    *,
    timeout_seconds: int,
    poll_seconds: float = 2.0,
) -> dict[str, Any]:
    deadline = time.monotonic() + max(1, timeout_seconds)
    last_status = ""
    while time.monotonic() < deadline:
        task = client.request("GET", f"/tasks/{urllib.parse.quote(task_id)}")
        status = str((task or {}).get("status") or "")
        if status != last_status:
            print(f"validation task {task_id}: {status}", flush=True)
            last_status = status
        if status == "completed":
            result = task.get("result")
            if not isinstance(result, dict):
                raise ReleasePipelineError("validation task completed without release result")
            return result
        if status in {"failed", "cancelled"}:
            raise ReleasePipelineError(
                str(task.get("error") or task.get("message") or f"validation task {status}")
            )
        time.sleep(max(0.2, poll_seconds))
    raise ReleasePipelineError(
        f"validation task {task_id} did not finish within {timeout_seconds} seconds"
    )


def validate_release_by_id(
    client: ReleaseApiClient,
    release_id: str,
    *,
    reason: str,
    timeout_seconds: int,
    approve_unsigned_desktop_version: str = "",
) -> dict[str, Any]:
    created = client.request(
        "POST",
        f"/api/admin/releases/{urllib.parse.quote(release_id)}/validate-task",
        client.action_payload(reason, approve_unsigned_desktop_version),
    )
    task_id = str((created or {}).get("task_id") or "")
    if not task_id:
        raise ReleasePipelineError("validation endpoint did not return task_id")
    return wait_for_task(client, task_id, timeout_seconds=timeout_seconds)


def command_plan(args: argparse.Namespace) -> int:
    impact = classify_changed_paths(changed_paths(args.base_ref, args.head_ref))
    print(json.dumps(impact, ensure_ascii=False, indent=2))
    return 0


def command_run(args: argparse.Namespace) -> int:
    assert_clean_worktree(allow_untracked=args.allow_untracked)
    upstream = assert_head_is_pushed()
    git_commit = current_head()
    impact = classify_changed_paths(changed_paths(args.base_ref, "HEAD"))
    draft_payload, artifact_payload = normalize_manifest(
        _load_json(args.manifest), impact=impact, git_commit=git_commit
    )
    draft_payload.update({"actor_type": args.actor_type, "reason": args.reason})

    desktop_signature_mode = ""
    approve_unsigned_version = ""
    if artifact_payload is not None:
        desktop_signature_mode = str(artifact_payload.pop("_desktop_signature_mode"))
        if desktop_signature_mode == "detached_ed25519":
            approve_unsigned_version = str(args.approve_unsigned_desktop or "")
            if approve_unsigned_version != str(artifact_payload["desktop_version"]):
                raise ReleasePipelineError(
                    "detached Ed25519 publication requires --approve-unsigned-desktop "
                    "to exactly equal the desktop artifact version"
                )
    if args.publish and args.approve_publish != draft_payload["version"]:
        raise ReleasePipelineError(
            "publishing requires --approve-publish to exactly equal the manifest version"
        )

    client = _client(args)
    health = client.request("GET", "/health")
    if str((health or {}).get("status") or "").lower() not in {"ok", "healthy"}:
        raise ReleasePipelineError("public service health check did not return ok")

    release = client.request("POST", "/api/admin/releases", draft_payload)
    release_id = str((release or {}).get("id") or "")
    if not release_id:
        raise ReleasePipelineError("release draft creation did not return an id")
    print(f"created release draft {release_id} for {draft_payload['version']}", flush=True)

    if artifact_payload is not None:
        artifact_payload = {
            **artifact_payload,
            "actor_type": args.actor_type,
            "reason": args.reason,
        }
        client.request(
            "PUT",
            f"/api/admin/releases/{urllib.parse.quote(release_id)}/desktop-artifact",
            artifact_payload,
        )
        print(f"registered {desktop_signature_mode} desktop artifact metadata", flush=True)
    release = validate_release_by_id(
        client,
        release_id,
        reason=args.reason,
        timeout_seconds=args.validation_timeout,
        approve_unsigned_desktop_version=approve_unsigned_version,
    )
    print(f"validated release {release_id}", flush=True)

    if args.publish:
        release = client.request(
            "POST",
            f"/api/admin/releases/{urllib.parse.quote(release_id)}/publish",
            client.action_payload(args.reason, approve_unsigned_version),
            timeout=180,
        )
        print(f"published release {release_id}", flush=True)
    else:
        print("release remains validated; publish it from the admin center after review", flush=True)

    output = {
        "release_id": release_id,
        "version": draft_payload["version"],
        "status": str((release or {}).get("status") or "validated"),
        "git_commit": git_commit,
        "upstream": upstream,
        "impact": impact,
    }
    print(json.dumps(output, ensure_ascii=False, indent=2))
    return 0


def command_validate(args: argparse.Namespace) -> int:
    client = _client(args)
    release = validate_release_by_id(
        client,
        args.release_id,
        reason=args.reason,
        timeout_seconds=args.validation_timeout,
        approve_unsigned_desktop_version=str(args.approve_unsigned_desktop or ""),
    )
    print(json.dumps(release, ensure_ascii=False, indent=2))
    return 0


def command_publish(args: argparse.Namespace) -> int:
    if not args.approve_publish:
        raise ReleasePipelineError("--approve-publish VERSION is required")
    client = _client(args)
    current = client.request(
        "GET", f"/api/admin/releases/{urllib.parse.quote(args.release_id)}"
    )
    if str((current or {}).get("version") or "") != args.approve_publish:
        raise ReleasePipelineError("approved version does not match the selected release")
    published = client.request(
        "POST",
        f"/api/admin/releases/{urllib.parse.quote(args.release_id)}/publish",
        client.action_payload(args.reason, str(args.approve_unsigned_desktop or "")),
        timeout=180,
    )
    print(json.dumps(published, ensure_ascii=False, indent=2))
    return 0


def _add_api_options(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--base-url",
        default=os.getenv("KB_RELEASE_BASE_URL", "https://your-domain.example:10443"),
    )
    parser.add_argument("--actor-type", choices=("codex", "ci"), default="codex")
    parser.add_argument("--reason", default="audited automated product release")
    parser.add_argument("--validation-timeout", type=int, default=600)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)

    plan = subparsers.add_parser("plan", help="classify changes without mutating the server")
    plan.add_argument("--base-ref", required=True)
    plan.add_argument("--head-ref", default="HEAD")
    plan.set_defaults(handler=command_plan)

    run = subparsers.add_parser("run", help="create, attach, validate, and optionally publish")
    _add_api_options(run)
    run.add_argument("--manifest", type=Path, required=True)
    run.add_argument("--base-ref", required=True)
    run.add_argument("--allow-untracked", action="store_true")
    run.add_argument("--publish", action="store_true")
    run.add_argument("--approve-publish", default="")
    run.add_argument("--approve-unsigned-desktop", default="")
    run.set_defaults(handler=command_run)

    validate = subparsers.add_parser("validate", help="validate an existing draft through the IO queue")
    _add_api_options(validate)
    validate.add_argument("release_id")
    validate.add_argument("--approve-unsigned-desktop", default="")
    validate.set_defaults(handler=command_validate)

    publish = subparsers.add_parser("publish", help="publish an already validated release")
    _add_api_options(publish)
    publish.add_argument("release_id")
    publish.add_argument("--approve-publish", required=True)
    publish.add_argument("--approve-unsigned-desktop", default="")
    publish.set_defaults(handler=command_publish)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.handler(args))
    except ReleasePipelineError as exc:
        print(f"release blocked: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
