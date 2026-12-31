"""Render and decode each public publishing-login QR without storing it.

This smoke test never prints or writes QR payloads.  It proves only that the
public login page can produce a QR that survives the same normalization path
used by the product; a human phone scan is still required to test login-state
handoff and account persistence.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import sys
import time
from pathlib import Path


BACKEND_DIR = Path(__file__).resolve().parents[1]
BACKEND_LIBS_DIR = BACKEND_DIR / "libs"
for import_root in (BACKEND_DIR, BACKEND_LIBS_DIR):
    if str(import_root) not in sys.path:
        sys.path.insert(0, str(import_root))

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

from app.services.publish_account_service import (  # noqa: E402
    EmbeddedLoginSession,
    PublishAccountService,
)
from social_upload.browser_runtime import get_browser_launch_options  # noqa: E402
from social_upload.su_utils.base_social_media import (  # noqa: E402
    PERMISSION_BLOCKER_SCRIPT,
    set_init_script,
)


PLATFORM_KEYS = ("douyin", "kuaishou", "xhs", "tencent")


async def probe_platform(
    playwright,
    platform_key: str,
    *,
    headless: bool,
    captures: int,
    capture_interval_seconds: float,
) -> dict[str, object]:
    service = PublishAccountService.__new__(PublishAccountService)
    session = EmbeddedLoginSession(
        session_id=f"smoke-{platform_key}",
        user_id="smoke",
        platform_key=platform_key,
        platform_label=platform_key,
        account_name="smoke",
    )
    options = get_browser_launch_options(
        headless=headless,
        args=service._get_embedded_login_launch_args(platform_key),
    )
    browser = await playwright.chromium.launch(**options)
    started_at = time.perf_counter()
    try:
        context = await browser.new_context(viewport={"width": 1280, "height": 920})
        if platform_key == "douyin":
            await context.add_init_script(script=PERMISSION_BLOCKER_SCRIPT)
        else:
            await set_init_script(context)
        page = await context.new_page()
        panel, _, _ = await service._prepare_embedded_login_page(page, session)
        output_size = ""
        for capture_index in range(captures):
            if capture_index:
                await page.wait_for_timeout(round(capture_interval_seconds * 1000))
            data_url = await service._get_embedded_login_qr_image(page, platform_key, panel)
            image_bytes = base64.b64decode(data_url.split(",", 1)[1])
            image = cv2.imdecode(np.frombuffer(image_bytes, dtype=np.uint8), cv2.IMREAD_GRAYSCALE)
            if image is None:
                raise RuntimeError("returned QR image could not be opened")
            decoded_value, _, _ = cv2.QRCodeDetector().detectAndDecode(image)
            if not decoded_value:
                raise RuntimeError(f"capture {capture_index + 1} failed final QR decode")
            output_size = f"{image.shape[1]}x{image.shape[0]}"
        return {
            "platform": platform_key,
            "elapsed_seconds": round(time.perf_counter() - started_at, 2),
            "output_size": output_size,
            "captures": captures,
            "tmp_dir": options["env"]["TMPDIR"],
            "uses_dev_shm": "--disable-dev-shm-usage"
            in options.get("ignore_default_args", []),
        }
    finally:
        await browser.close()


async def run_matrix(
    platforms: list[str],
    *,
    headless: bool,
    captures: int,
    capture_interval_seconds: float,
) -> None:
    async with async_playwright() as playwright:
        for platform_key in platforms:
            result = await probe_platform(
                playwright,
                platform_key,
                headless=headless,
                captures=captures,
                capture_interval_seconds=capture_interval_seconds,
            )
            print(
                "{platform}: PASS captures={captures} elapsed={elapsed_seconds:.2f}s output={output_size} "
                "tmp={tmp_dir} dev_shm={uses_dev_shm}".format(**result)
            )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", action="append", choices=PLATFORM_KEYS, dest="platforms")
    parser.add_argument("--headed", action="store_true")
    parser.add_argument("--captures", type=int, choices=range(1, 6), default=3)
    parser.add_argument("--capture-interval", type=float, default=12.0)
    args = parser.parse_args()
    if not 0 <= args.capture_interval <= 60:
        parser.error("--capture-interval must be between 0 and 60 seconds")
    asyncio.run(
        run_matrix(
            args.platforms or list(PLATFORM_KEYS),
            headless=not args.headed,
            captures=args.captures,
            capture_interval_seconds=args.capture_interval,
        )
    )


if __name__ == "__main__":
    main()
