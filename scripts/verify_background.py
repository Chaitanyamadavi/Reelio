"""Exercise templates, playback, live controls and export on a disposable local server.

Run after npm run build with backend/.venv/bin/python scripts/verify_background.py.
"""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic

import cv2
import numpy as np
from playwright.sync_api import expect, sync_playwright
from verify_workflow import ROOT, instance


def check(page, api, folder):
    page.set_default_timeout(20000)

    def wait(expression, arg=None):
        deadline = monotonic() + 10
        while not page.evaluate(expression, arg):
            if monotonic() > deadline:
                raise AssertionError(expression)
            page.wait_for_timeout(100)

    def button(title):
        return page.get_by_role("button", name=title, exact=True)

    def slider(title, value):
        page.get_by_label(title, exact=True).fill(str(value))

    page.goto(str(api.base_url))
    cards = page.locator("#templates video")
    expect(cards).to_have_count(5)
    cards.first.scroll_into_view_if_needed()
    wait(
        "Array.from(document.querySelectorAll('#templates video')).every(v => v.currentTime > 0 && v.videoHeight * 9 === v.videoWidth * 16)"
    )
    source = ROOT / "frontend/src/assets/clean-cut-before.mp4"
    canvas = page.get_by_label("Background composition")
    catalog = api.get("/api/visual/backgrounds").raise_for_status().json()

    def start(preset):
        name = preset.replace("-", " ").title()
        with page.expect_file_chooser() as dialog:
            button(f"Use {name} template").click()
        dialog.value.set_files(source)
        button("Create video").click()
        link = page.get_by_role("link", name="Open in Editor", exact=True)
        expect(link).to_be_visible(timeout=30000)
        assert "#editor" not in page.url
        page.goto(str(api.base_url) + link.get_attribute("href"))
        expect(canvas).to_be_visible(timeout=30000)
        project = page.url.split("/")[-2]
        saved = (
            api.get(f"/api/projects/{project}/timeline/state").raise_for_status().json()
        )
        assert saved["timeline"]["background"] == catalog[preset]
        assert len(saved["timeline"]["tracks"][0]["clips"]) == 1

    start("classic-blur")
    preview = page.locator(".program-picture > video").first
    button("Play").click()
    wait("document.querySelector('.program-picture video').currentTime > 0.45")
    button("Pause").click()
    slider("Scrub preview", 1500000)
    wait(
        "Math.abs(document.querySelector('.program-picture video').currentTime - 1.5) < 0.01"
    )
    assert not preview.evaluate("v=>v.muted")
    expect(page.locator(".program-picture > video")).to_have_count(1)
    slider("Gaussian blur", 85)
    slider("Foreground Y", 24)
    slider("Background X", 65)
    page.get_by_label("Export resolution").select_option("720")
    identifier = page.url.split("/")[-2]
    state = f"/api/projects/{identifier}/timeline/state"
    wait(
        """async url => {
      const bg = (await (await fetch(url)).json()).timeline.background
      return bg.width === 720 && bg.blur === 85 && bg.foreground_y === .24 && bg.x === .65
    }""",
        arg=state,
    )
    page.reload()
    expect(page.get_by_label("Gaussian blur")).to_have_value("85")
    slider("Scrub preview", 1500000)
    wait("""() => {
        const v=document.querySelector('.program-picture video')
        return v && !v.seeking && v.readyState >= 2 && Math.abs(v.currentTime-1.5)<.01
    }""")
    page.wait_for_timeout(200)
    pixels = canvas.evaluate("""c=>{
        const a=document.createElement("canvas")
        a.width=36;a.height=64
        const ctx=a.getContext("2d")
        ctx.drawImage(c,0,0,36,64)
        return Array.from(ctx.getImageData(0,0,36,64).data)
    }""")
    button("Export").click()
    button("Export MP4").click()
    download = page.get_by_role("link", name="Download MP4", exact=True)
    expect(download).to_be_visible(timeout=120000)
    target = folder / "export.mp4"
    target.write_bytes(
        api.get(download.get_attribute("href")).raise_for_status().content
    )

    def streams(path):
        return json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", path]
            )
        )["streams"]

    original = streams(source)
    output = streams(target)
    assert sorted(s["codec_type"] for s in output) == ["audio", "video"]
    video = next(s for s in output if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (720, 1280)
    assert (
        video["r_frame_rate"]
        == next(s for s in original if s["codec_type"] == "video")["r_frame_rate"]
    )
    assert abs(float(output[0]["duration"]) - float(output[1]["duration"])) < 0.05

    reader = cv2.VideoCapture(str(target))
    reader.set(cv2.CAP_PROP_POS_MSEC, 1500)
    ok, frame = reader.read()
    reader.release()
    assert ok
    actual = cv2.resize(frame, (36, 64), interpolation=cv2.INTER_AREA)[:, :, ::-1]
    live = np.array(pixels).reshape(64, 36, 4)[:, :, :3]
    difference = np.abs(actual - live).mean()
    print(
        "720x1280",
        video["r_frame_rate"],
        "fps, mean preview/export RGB difference",
        round(difference, 2),
    )
    assert difference < 15

    button("Background").click()
    quality = page.get_by_label("Preview quality")
    quality.select_option("proxy")
    expect(quality).to_have_value("proxy", timeout=60000)
    expect(page.locator(".program-picture > video")).to_have_count(1)
    wait("""() => {
        const v=document.querySelector('.program-picture video')
        return v.src.includes('/exports/') && v.readyState>=2 && !v.seeking
    }""")
    slider("Scrub preview", 2000000)
    wait("Math.abs(document.querySelector('.program-picture video').currentTime-2)<.01")
    assert preview.evaluate("v => v.videoHeight <= 360")
    photo = folder / "test.png"
    cv2.imwrite(str(photo), np.full((50, 50, 3), (0, 255, 0), np.uint8))
    page.get_by_label("Media file", exact=True).set_input_files(
        [photo, ROOT / "frontend/src/assets/caption-studio.mp4"]
    )
    expect(page.get_by_text("caption-studio.mp4", exact=True).first).to_be_visible(
        timeout=15000
    )
    mode = page.get_by_label("Background type")
    mode.select_option("image")
    wait(
        "document.querySelector('.program-picture canvas').getContext('2d').getImageData(8,8,1,1).data[1]>235"
    )
    mode.select_option("video")
    other = page.locator(".program-picture > video[hidden]")
    expect(other).to_have_count(1)
    slider("Scrub preview", 3000000)
    wait(
        "Math.abs(document.querySelector('.program-picture video[hidden]').currentTime-3)<.01"
    )
    assert other.evaluate("v=>v.muted")
    expect(page.locator(".save-state")).to_have_text("Saved locally")
    button("Remove background").click()
    expect(canvas).to_have_count(0)
    button("Undo").click()
    expect(mode).to_have_value("video")
    button("Redo").click()
    expect(canvas).to_have_count(0)
    print("Verified proxy seeking, imported image, muted custom video and undo/redo")
    for preset in ("cinematic-blur", "dynamic-fill", "anime-shorts", "podcast-shorts"):
        page.goto(str(api.base_url))
        start(preset)
        wait("""() => {
            const c=document.querySelector(".program-picture canvas")
            return c.getContext("2d").getImageData(10,10,1,1).data[3]===255
        }""")
    print("Verified all five file pickers and saved preset settings")


def main():
    with (
        TemporaryDirectory() as d,
        instance(Path(d)) as (api, _),
        sync_playwright() as p,
    ):
        browser = p.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", errors.append)
        try:
            check(page, api, Path(d))
            assert not errors, errors
        except Exception:
            print(
                page.locator(".program-picture video").evaluate_all(
                    "items => items.map(v=>[v.src,v.readyState,v.duration,v.currentTime])"
                )
            )
            print(page.url, page.locator("body").inner_text()[:1250])
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
