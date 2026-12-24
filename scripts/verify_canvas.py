"""Exercise manual and automated canvas changes with the built app on a disposable port."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import numpy as np
from playwright.sync_api import expect, sync_playwright
from verify_workflow import ROOT, instance


def verify(page, api, folder):
    errors = []
    page.on("pageerror", lambda exc: (print(exc.stack), errors.append(str(exc))))
    page.set_default_timeout(20000)
    video = ROOT / "frontend/src/assets/clean-cut-before.mp4"
    project = (
        api.post("/api/projects", json={"name": "Canvas check"})
        .raise_for_status()
        .json()["id"]
    )
    path = "/api/projects/" + project
    media = (
        api.post(
            path + "/assets?filename=source.mp4&initialize_timeline=true",
            headers={"Content-Type": "application/octet-stream"},
            content=video.read_bytes(),
        )
        .raise_for_status()
        .json()
    )

    def state():
        return api.get(path + "/timeline/state").raise_for_status().json()

    def persisted(rev):
        end = monotonic() + 30
        while monotonic() < end:
            data = state()
            if data["revision"] > rev:
                return data["revision"]
            sleep(0.15)
        raise AssertionError("edit did not persist")

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    rev = state()["revision"]
    page.goto(str(api.base_url) + "#editor/" + project + "/manual")
    player = page.locator(".program-picture > video").first
    player.wait_for()
    page.get_by_label("Scrub preview").fill("1200000")
    page.wait_for_function(
        "Math.abs(document.querySelector('.program-picture video').currentTime-1.2)<0.05"
    )
    player.evaluate("v=>window.originalPlayer=v")
    button("4:5").click()
    expect(button("4:5")).to_have_attribute("aria-pressed", "true")
    rev = persisted(rev)
    assert player.evaluate(
        "v=>v===window.originalPlayer && Math.abs(v.currentTime-1.2)<0.05"
    )
    button("Canvas controls").click()
    page.get_by_label("Canvas resolution").select_option("720")
    rev = persisted(rev)
    button("Done").click()
    page.get_by_label("Video fitting mode").select_option("manual")
    rev = persisted(rev)
    button("Done").click()
    canvas = page.locator(".program-picture")
    rect = canvas.bounding_box()
    assert abs(rect["width"] / rect["height"] - 0.8) < 0.01
    x, y = rect["x"] + rect["width"] * 0.5, rect["y"] + rect["height"] * 0.5
    page.mouse.move(x, y)
    page.mouse.down()
    page.mouse.move(x + rect["width"] * 0.15, y)
    page.mouse.up()
    rev = persisted(rev)
    assert abs(state()["timeline"]["canvas"]["framing"]["x"] - 0.15) < 0.02
    page.mouse.wheel(0, -120)
    rev = persisted(rev)
    assert state()["timeline"]["canvas"]["framing"]["scale"] > 1
    button("Safe-area guides").click()
    expect(page.locator(".canvas-guides")).to_be_visible()
    button("Undo").click()
    rev = persisted(rev)
    button("Redo").click()
    rev = persisted(rev)
    page.reload()
    expect(button("4:5")).to_have_attribute("aria-pressed", "true")
    expect(page.get_by_label("Video fitting mode")).to_have_value("manual")
    page.get_by_label("Scrub preview").fill("1200000")
    page.wait_for_function("""() => {
        const v=document.querySelector('.program-picture video')
        return v?.readyState >= 2 && !v.seeking && Math.abs(v.currentTime-1.2)<.05
    }""")
    # Read the actual DOM transform and the decoded frame on the canvas clock.
    preview = player.evaluate("""v=>{
        const outer=v.closest('.program-picture').getBoundingClientRect()
        const r=v.getBoundingClientRect()
        const c=document.createElement('canvas')
        c.width=144
        c.height=180
        const ctx=c.getContext('2d')
        ctx.fillRect(0,0,c.width,c.height)
        ctx.drawImage(v,(r.x-outer.x)*144/outer.width,(r.y-outer.y)*180/outer.height,
                         r.width*144/outer.width,r.height*180/outer.height)
        return Array.from(ctx.getImageData(0,0,144,180).data)
    }""")
    # A CSS max-width reset must not squash a zoomed image into the canvas.
    assert player.bounding_box()["width"] > canvas.bounding_box()["width"] * 1.1
    box = page.locator(".editor-inspector")
    if not box.locator(".ratio-exports").is_visible():
        page.get_by_role("button", name="Export", exact=True).first.click()
    panel = box.locator(".ratio-exports")
    panel.locator("summary").click()
    panel.get_by_label("4:5", exact=True).check()
    panel.get_by_label("1:1", exact=True).check()
    button("Export versions (2)").click()
    expect(panel.locator("a")).to_have_count(2, timeout=150000)
    for i, (width, height) in enumerate([(720, 900), (720, 720)]):
        output = folder / f"output-{i}.mp4"
        output.write_bytes(
            api.get(panel.locator("a").nth(i).get_attribute("href"))
            .raise_for_status()
            .content
        )
        info = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-show_streams", "-of", "json", output]
            )
        )
        stream = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert (stream["width"], stream["height"]) == (width, height)
        if i == 0:
            pixels = subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    # At 24 fps the frame on screen at 1.2s starts at 28/24.
                    # Seeking to 1.2 in FFmpeg selects the following frame.
                    "-ss",
                    "1.166666",
                    "-i",
                    output,
                    "-frames:v",
                    "1",
                    "-vf",
                    "scale=144:180",
                    "-pix_fmt",
                    "rgb24",
                    "-f",
                    "rawvideo",
                    "-",
                ]
            )
            actual = np.frombuffer(pixels, dtype=np.uint8).reshape(-1, 3)
            expected = np.asarray(preview).reshape(-1, 4)[:, :3]
            error = np.abs(actual - expected).mean()
            print(f"Preview to export mean channel error {error:.2f}/255 at 1.2s")
            assert error < 13
    assert state()["revision"] == rev
    print(
        "Manual preview stayed mounted. Seeking, drag, zoom, history and two exports passed."
    )
    button("Canvas controls").click()
    page.get_by_label("Frame current clip only").check()
    page.get_by_label("Video fitting mode").select_option("fill")
    button("3:2").click()
    rev = persisted(rev + 1)
    timeline = state()["timeline"]
    assert timeline["tracks"][0]["clips"][0]["framing"]["mode"] == "fill"
    assert timeline["canvas"]["aspect"] == "3:2"
    assert timeline["canvas"]["framing"]["mode"] == "manual"
    button("Canvas controls").click()
    button("Reset framing").click()
    rev = persisted(rev)
    assert not state()["timeline"]["tracks"][0]["clips"][0].get("framing")
    button("Done").click()
    button("Custom").click()
    controls = page.locator(".canvas-controls")
    controls.get_by_label("Width").fill("501")
    controls.get_by_label("Height").fill("302")
    expect(button("Apply custom size")).to_be_disabled()
    controls.get_by_label("Width").fill("500")
    button("Apply custom size").click()
    rev = persisted(rev)
    assert state()["timeline"]["canvas"]["width"] == 500
    print("Clip overrides, project changes, reset and custom size validation passed.")
    drafts = []
    for key in ["classic-blur", "full-screen-crop"]:
        result = (
            api.post(
                path + "/clipping/whole",
                json={
                    "asset_id": media["id"],
                    "plan": {
                        "revision": rev,
                        "template_id": key,
                        "output": {"width": 720},
                        "canvas": {"aspect": "2:3", "edge": 720},
                    },
                },
                timeout=60,
            )
            .raise_for_status()
            .json()
        )
        drafts.append(result["items"][0]["short"]["project_id"])
    page.evaluate(
        "value=>sessionStorage.setItem('reelio:production:v1',JSON.stringify(value))",
        {
            "project": project,
            "asset": media["id"],
            "children": drafts,
            "mode": "auto",
            "target": 2,
            "treatment": {
                "template_id": "classic-blur",
                "style": {"name": "Classic Blur"},
                "options": {
                    "whole": True,
                    "width": 720,
                    "window": {"min_seconds": 15, "max_seconds": 60},
                },
            },
        },
    )
    page.goto(str(api.base_url))
    button("Resume last results").click()
    expect(button("2:3")).to_have_attribute("aria-pressed", "true")
    button("1:1").click()
    expect(page.locator(".short-live .program-picture")).to_be_visible()
    expect(button("Apply ratio to all")).to_be_enabled(timeout=30000)
    button("Apply ratio to all").click()
    end = monotonic() + 20
    while monotonic() < end:
        ratios = [
            api.get(path + "/clipping/shorts/" + child).json()["canvas"]["aspect"]
            for child in drafts
        ]
        if ratios == ["1:1", "1:1"]:
            break
        sleep(0.25)
    assert ratios == ["1:1", "1:1"], ratios
    print("Generated drafts, live square framing and applying to all passed.")

    def draft(index):
        return (
            api.get(path + "/clipping/shorts/" + drafts[index])
            .raise_for_status()
            .json()
        )

    original, sibling = draft(0), draft(1)
    expect(button("Add 1 second to the start")).to_be_disabled()
    expect(button("Add 1 second to the end")).to_be_disabled()
    start, end = original["start_us"], original["end_us"]
    for edge, delta in [("start", -1), ("end", -1), ("start", 1), ("end", 1)]:
        label = "Add 1 second to the " if delta == 1 else "Remove 1 second from the "
        button(label + edge).click()
        if edge == "start":
            start -= delta * 1_000_000
        else:
            end += delta * 1_000_000
        expect(page.get_by_label("Scrub preview")).to_have_attribute(
            "max", str(end - start)
        )
        edited = draft(0)
        assert (edited["start_us"], edited["end_us"]) == (start, end)
        assert edited["canvas"] == original["canvas"]
    assert draft(1) == sibling
    assert not errors, errors
    print(
        "All four duration buttons updated the saved short and live preview independently."
    )


if __name__ == "__main__":
    with (
        TemporaryDirectory() as d,
        instance(Path(d)) as (api, _),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome"),
            args=["--disable-gpu", "--num-raster-threads=1"],
        )
        page = browser.new_page(viewport={"width": 1340, "height": 900})
        try:
            verify(page, api, Path(d))
        except Exception:
            print(page.locator("body").inner_text()[:1200])
            print((Path(d) / "api.log").read_text()[-500:])
            raise
        finally:
            browser.close()
