from __future__ import annotations

import asyncio
import base64
import os
from contextlib import suppress
from math import ceil, floor
from pathlib import Path
from time import monotonic
from typing import TYPE_CHECKING

from reelio_core.capture import (
    BrandCandidates,
    CaptureRequest,
    Cursor,
    Navigate,
    Recording,
    Resize,
    Screenshot,
    Scroll,
    Target,
    Wait,
    capture_origin,
    request_origins,
    validate_plan,
)
from reelio_render.control import PROFILES
from reelio_render.errors import RenderFailed
from reelio_render.motion import _chrome

from .network import CaptureProxy

if TYPE_CHECKING:
    from playwright.async_api import Page

MAX_CAPTURE_EDGE = 2400
MAX_CAPTURE_PIXELS = 4_000_000
DEADLINE_SECONDS = 65

# These are fixed scripts. Selectors and coordinates are passed as data.
DIMENSIONS = """() => ({
  width: Math.max(innerWidth, document.documentElement.scrollWidth),
  height: Math.max(innerHeight, document.documentElement.scrollHeight),
})"""
CURSOR = """({x, y, click}) => {
  let cursor = document.getElementById('reelio-capture-pointer');
  if (!cursor) {
    cursor = document.createElement('div');
    cursor.id = 'reelio-capture-pointer';
    document.documentElement.append(cursor);
  }
  Object.assign(cursor.style, {
    position: 'fixed', zIndex: '2147483647', pointerEvents: 'none',
    left: x + 'px', top: y + 'px', width: '14px', height: '14px',
    background: click ? '#fccc49' : '#fafafa', border: '2px solid #25263b',
    boxShadow: click ? '0 0 0 9px #fccc4980' : '0 1px 5px #0008',
    borderRadius: '50%', transform: 'translate(-50%, -50%)'
  });
}"""
HIGHLIGHT = """(element) => {
  element.style.setProperty('outline', '3px solid #46e2bc', 'important');
  element.style.setProperty('outline-offset', '3px', 'important');
}"""
BRAND = r"""() => {
  const colours = new Set(), fonts = new Set();
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_ELEMENT);
  const nodes = [document.body];
  while (nodes.length < 160 && walker.nextNode()) nodes.push(walker.currentNode);
  for (const node of nodes) {
    const style = getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    for (const value of [style.color, style.backgroundColor, style.borderColor]) {
      const match = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(value);
      if (match) colours.add('#' + match.slice(1).map((n) => Number(n).toString(16).padStart(2, '0')).join('').toUpperCase());
    }
    for (const font of style.fontFamily.split(',').slice(0, 5)) {
      const candidate = font.trim().replace(/^["']|["']$/g, '');
      if (/^[\w -]{1,80}$/.test(candidate)) fonts.add(candidate);
    }
  }
  return { colours: [...colours].slice(0, 12), fonts: [...fonts].slice(0, 12) };
}"""


async def navigate(page: Page, url: str, development) -> None:
    capture_origin(url, development)
    response = await page.goto(url, wait_until="domcontentloaded", timeout=8000)
    capture_origin(page.url, development)
    if response is None or not response.ok:
        raise RenderFailed("The website did not return a successful page.")


async def perform(page: Page, step, development, recording: bool = False) -> None:
    if isinstance(step, Navigate):
        await navigate(page, step.url, development)
    elif isinstance(step, Wait):
        await asyncio.sleep(step.ms / 1000)
    elif isinstance(step, Resize):
        await page.set_viewport_size(step.viewport.size())
    elif isinstance(step, Scroll):
        count = max(1, ceil(step.ms / 40))
        previous = 0
        for index in range(1, count + 1):
            fraction = index / count
            current = round(step.pixels * (3 * fraction**2 - 2 * fraction**3))
            await page.mouse.wheel(0, current - previous)
            previous = current
            if step.ms:
                await asyncio.sleep(step.ms / count / 1000)
    elif isinstance(step, Cursor):
        viewport = page.viewport_size
        x, y = min(step.x, viewport["width"] - 1), min(step.y, viewport["height"] - 1)
        await page.mouse.move(x, y, steps=8)
        await page.evaluate(CURSOR, {"x": x, "y": y, "click": False})
    elif isinstance(step, Target):
        target = page.locator(step.selector)
        if step.operation == "highlight":
            await target.scroll_into_view_if_needed(timeout=2500)
            await target.evaluate(HIGHLIGHT, timeout=2500)
        else:
            await target.hover(timeout=2500)
            box = await target.bounding_box(timeout=2500)
            if box:
                point = {
                    "x": box["x"] + box["width"] / 2,
                    "y": box["y"] + box["height"] / 2,
                }
                await page.evaluate(
                    CURSOR, {**point, "click": step.operation == "click"}
                )
            if step.operation == "click":
                await target.click(timeout=2500, no_wait_after=True)
                if recording and box:
                    await asyncio.sleep(0.22)
                    with suppress(Exception):
                        await page.evaluate(CURSOR, {**point, "click": False})
    capture_origin(page.url, development)


async def screenshot(page: Page, step: Screenshot, path: Path) -> None:
    if not (step.selector or step.full_page):
        await page.screenshot(
            path=path, timeout=5000, animations="disabled", caret="hide"
        )
        return
    if step.selector:
        target = page.locator(step.selector)
        await target.scroll_into_view_if_needed(timeout=2500)
        bounds = await target.bounding_box(timeout=2500)
        if not bounds:
            raise RenderFailed("The selected element is hidden.")
        scroll = await page.evaluate("() => ({x: scrollX, y: scrollY})")
        x = max(0, floor(bounds["x"] + scroll["x"]))
        y = max(0, floor(bounds["y"] + scroll["y"]))
        width, height = ceil(bounds["width"]), ceil(bounds["height"])
    else:
        bounds = await page.evaluate(DIMENSIONS)
        x = y = 0
        width, height = ceil(bounds["width"]), ceil(bounds["height"])
    if not bounded({"width": width, "height": height}):
        raise RenderFailed(
            "The page or element exceeds capture limits. Capture a smaller area."
        )
    session = await page.context.new_cdp_session(page)
    try:
        image = await session.send(
            "Page.captureScreenshot",
            {
                "format": "png",
                "captureBeyondViewport": True,
                "clip": {"x": x, "y": y, "width": width, "height": height, "scale": 1},
            },
        )
        path.write_bytes(base64.b64decode(image["data"]))
    finally:
        await session.detach()
    if path.stat().st_size > 24 * 1024 * 1024:
        raise RenderFailed("The screenshot exceeds the capture size limit.")


def bounded(box) -> bool:
    width, height = box["width"], box["height"]
    return (
        0 < width <= MAX_CAPTURE_EDGE
        and 0 < height <= MAX_CAPTURE_EDGE
        and width * height <= MAX_CAPTURE_PIXELS
    )


async def record(
    page: Page,
    step: Recording,
    path: Path,
    request: CaptureRequest,
    development,
) -> tuple[int, int, int]:
    size = page.viewport_size
    width, height = (max(2, size[key] // 2 * 2) for key in ("width", "height"))
    fps = {"eco": 15, "balanced": 20, "performance": 24}[request.mode]
    count = ceil(step.duration_ms * fps / 1000)
    cdp = await page.context.new_cdp_session(page)
    latest = None
    frame_bytes = 0

    async def on_frame(event):
        nonlocal latest
        if len(event["data"]) < 2_000_000:
            latest = event["data"]
        await cdp.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]})

    cdp.on("Page.screencastFrame", on_frame)
    await cdp.send(
        "Page.startScreencast",
        {
            "format": "jpeg",
            "quality": 80,
            "maxWidth": width,
            "maxHeight": height,
            "everyNthFrame": 1,
        },
    )

    async def actions():
        for action in step.actions:
            await perform(page, action, development, recording=True)

    previous = None
    clock = monotonic()

    async def sample():
        nonlocal previous, frame_bytes
        for frame in range(count):
            await asyncio.sleep(max(0, clock + frame / fps - monotonic()))
            if sequence.done():
                sequence.result()
            if latest and latest != previous:
                data = base64.b64decode(latest)
                frame_bytes += len(data)
                if frame_bytes > 96 * 1024 * 1024:
                    raise RenderFailed(
                        "Browser recording exceeded its temporary storage limit."
                    )
                last = path.parent / f"sample-{frame:04}.jpg"
                last.write_bytes(data)
                previous = latest
            elif previous is None:
                continue
            os.link(last, path.parent / f"record-{frame:04}.jpg")
            # Fill any startup interval with the first available frame.
            if frame and not (path.parent / "record-0000.jpg").exists():
                for start in range(frame):
                    os.link(last, path.parent / f"record-{start:04}.jpg")

    sequence = asyncio.create_task(actions())
    try:
        await sample()
        await asyncio.sleep(max(0, clock + step.duration_ms / 1000 - monotonic()))
        if not sequence.done():
            raise RenderFailed(
                "The interaction sequence did not finish within the recording window."
            )
        sequence.result()
    finally:
        sequence.cancel()
        try:
            await asyncio.gather(sequence, return_exceptions=True)
        finally:
            with suppress(Exception):
                await cdp.send("Page.stopScreencast")
                await cdp.detach()
    if previous is None:
        raise RenderFailed("Chromium did not return recording frames.")
    return width, height, fps


async def encode_recording(path: Path, dimensions, mode, ffmpeg: str):
    width, height, fps = dimensions
    process = await asyncio.create_subprocess_exec(
        ffmpeg,
        "-nostdin",
        "-loglevel",
        "error",
        "-threads",
        "1",
        "-filter_threads",
        "1",
        "-framerate",
        str(fps),
        "-i",
        str(path.parent / "record-%04d.jpg"),
        "-vf",
        f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        str(PROFILES[mode].threads),
        "-movflags",
        "+faststart",
        str(path),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        if await process.wait() != 0:
            raise RenderFailed("FFmpeg could not encode the browser recording.")
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def run_capture(
    request: CaptureRequest, work: Path, ffmpeg: str, report
) -> tuple[list[Path], BrandCandidates]:
    try:
        from playwright.async_api import Error, async_playwright
    except ImportError as error:
        raise RenderFailed(
            "Enable the optional Playwright capture dependency before capturing websites."
        ) from error
    development = validate_plan(request)
    proxy = CaptureProxy(development, request_origins(request, development))
    paths = []
    encoding = None
    try:
        async with (
            asyncio.timeout(DEADLINE_SECONDS),
            proxy.serve() as server,
            async_playwright() as playwright,
        ):
            browser = await playwright.chromium.launch(
                executable_path=_chrome(),
                headless=True,
                chromium_sandbox=True,
                proxy={"server": server, "bypass": "<-loopback>"},
                args=[
                    "--disable-quic",
                    "--disable-background-networking",
                    "--disable-gpu",
                    "--disable-features=WebRtcHideLocalIpsWithMdns",
                    "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
                    "--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1",
                ],
                timeout=8000,
            )
            try:
                context = await browser.new_context(
                    viewport=request.viewport.size(),
                    device_scale_factor=1,
                    has_touch=request.viewport.preset == "mobile",
                    is_mobile=request.viewport.preset == "mobile",
                    service_workers="block",
                    permissions=[],
                    accept_downloads=False,
                )
                try:

                    async def allow(route):
                        try:
                            if route.request.method not in {"GET", "HEAD"}:
                                raise ValueError("Capture only reads approved pages.")
                            proxy.target(route.request.url)
                        except ValueError:
                            await route.abort()
                        else:
                            await route.continue_()

                    await context.route("**/*", allow)
                    await context.route_web_socket(
                        "**/*", lambda socket: socket.close()
                    )
                    page = await context.new_page()
                    page.on("popup", lambda popup: popup.close())
                    page.set_default_timeout(3000)
                    report("Loading website", 10)
                    await navigate(page, request.url, development)
                    steps = list(request.steps)
                    if request.kind == "screenshot" and not any(
                        isinstance(step, Screenshot) for step in steps
                    ):
                        steps.append(Screenshot(operation="screenshot"))
                    if request.kind == "record" and not any(
                        isinstance(step, Recording) for step in steps
                    ):
                        steps.append(Recording(operation="record"))
                    for index, step in enumerate(steps):
                        report(
                            "Capturing website",
                            20 + round(60 * index / max(1, len(steps))),
                        )
                        if isinstance(step, Screenshot):
                            path = work / f"website-{index + 1}.png"
                            await screenshot(page, step, path)
                            paths.append(path)
                        elif isinstance(step, Recording):
                            path = work / f"browser-{index + 1}.mp4"
                            dimensions = await record(
                                page, step, path, request, development
                            )
                            encoding = path, dimensions
                            paths.append(path)
                        else:
                            await perform(page, step, development)
                    capture_origin(page.url, development)
                    candidates = BrandCandidates.model_validate(
                        await page.evaluate(BRAND)
                    )
                finally:
                    await context.close()
            finally:
                await browser.close()
            if encoding:
                report("Encoding browser recording", 85)
                await encode_recording(*encoding, request.mode, ffmpeg)
    except TimeoutError as error:
        raise RenderFailed("Website capture exceeded its time limit.") from error
    except (Error, ValueError) as error:
        raise RenderFailed(
            "Website capture was blocked or a page or selector did not load within its limits."
        ) from error
    return paths, candidates
