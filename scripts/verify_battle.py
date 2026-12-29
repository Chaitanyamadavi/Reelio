"""Browser acceptance. Supply authorized score and effect files to exercise the audio mix."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_workflow import ROOT, instance


def verify(folder, output, score, impact):
    with instance(folder) as (api, _), sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome"),
            args=["--disable-gpu", "--num-raster-threads=1"],
        )
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.on("pageerror", lambda error: print(error))
        page.on(
            "response", lambda r: print(r.status, r.url) if r.status >= 400 else None
        )
        page.set_default_timeout(15000)

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def label(name):
            if name in ("Style", "Canvas", "Music", "Impact sound", "Action", "Camera"):
                return page.get_by_role("combobox", name=name, exact=True)
            return page.get_by_label(name, exact=True)

        try:
            page.goto(str(api.base_url).rstrip("/") + "/#battle")
            button("Create battle").click()
            label("Canvas").select_option("21:9")
            label("Style").select_option("cinematic")
            label("Story premise").fill(
                "Sorae leaps to defend the last beacon. A fracture threatens both rivals."
            )
            button("Replan story & replace shots").click()
            expect(label("Action").nth(1)).to_have_value("vault")
            for key, source in (("Music", score), ("Impact sound", impact)):
                if source:
                    label("Import " + key).set_input_files(source)
                    expect(label(key)).not_to_have_value("")
            button("Save board").click()
            expect(page.get_by_role("status")).to_have_text("Saved")
            page.reload()
            expect(label("Canvas")).to_have_value("21:9")
            expect(page.locator("img").first).to_be_visible()
            page.screenshot(path=output / "studio.png")
            root = "/api/projects/" + page.url.split("/")[-1]
            print("Saved and reopened", root)
            button("Generate all shots").click()
            expect(page.locator("video")).to_have_count(6, timeout=130000)
            expect(page.get_by_text("Motion Δ", exact=False)).to_have_count(
                6, timeout=45000
            )
            page.locator("video").first.evaluate(
                "async v=>{v.muted=true;await v.play();v.pause()}"
            )
            ids = page.locator("video").evaluate_all("vs=>vs.map(v=>v.src)")
            label("Camera").nth(2).select_option("pull")
            label("Retake shot 3").check()
            for other in [1, 2, 4, 5, 6]:
                label(f"Retake shot {other}").uncheck()
            button("Regenerate selected (1)").click()
            expect(page.locator("video").nth(2)).not_to_have_attribute(
                "src", ids[2], timeout=60000
            )
            expect(page.get_by_text("· reused", exact=False)).to_have_count(
                5, timeout=45000
            )
            expect(button("Assemble & export")).to_be_enabled(timeout=30000)
            revised = page.locator("video").evaluate_all("vs=>vs.map(v=>v.src)")
            assert [a == b for a, b in zip(ids, revised, strict=True)] == [
                True,
                True,
                False,
                True,
                True,
                True,
            ]
            print("Five cached scenes. Replaced third shot.")
            button("Assemble & export").click()
            download = page.get_by_role("link", name="Download MP4")
            expect(download).to_be_visible(timeout=150000)
            target = output / "beacon-at-dusk.mp4"
            target.write_bytes(
                api.get(download.get_attribute("href")).raise_for_status().content
            )
            timeline = api.get(root + "/timeline").raise_for_status().json()
            data = json.loads(
                subprocess.check_output(
                    ["ffprobe", "-v", "error", "-show_streams", "-of", "json", target]
                )
            )
            streams = {s["codec_type"]: s for s in data["streams"]}
            video = streams["video"]
            assert (video["width"], video["height"]) == (1680, 720)
            assert video["r_frame_rate"] == "24/1"
            if score:
                assert (
                    abs(float(streams["audio"]["duration"]) - float(video["duration"]))
                    < 0.06
                )
            subprocess.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", target, "-f", "null", "-"],
                check=True,
            )
            print("Decoded", target, video["nb_frames"], video["duration"], "seconds")
            print(
                "Cuts",
                [clip["timeline_start_us"] for clip in timeline["tracks"][0]["clips"]],
            )
            (output / "timeline.json").write_text(json.dumps(timeline, indent=2))
            editor = page.get_by_role(
                "link", name="Open in Editor", exact=False
            ).get_attribute("href")
            page.goto(str(api.base_url).rstrip("/") + "/" + editor)
            expect(page.get_by_role("heading", name="Beacon at dusk")).to_be_visible()
            expect(page.get_by_role("link", name="Battle Studio")).to_have_attribute(
                "href", "#battle/" + root.split("/")[-1]
            )
            print("Timeline reopened in the editor")
        except Exception:
            print(page.locator("body").inner_text()[:1800])
            print((folder / "api.log").read_text()[-1200:])
            page.screenshot(path=output / "failure.png")
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--score", type=Path)
    parser.add_argument("--impact", type=Path)
    args = parser.parse_args()
    out = ROOT / "artifacts/battle"
    out.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), out, args.score, args.impact)
