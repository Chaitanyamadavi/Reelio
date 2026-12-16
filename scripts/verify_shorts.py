"""Exercise local Shorts in Chrome against a running test instance of Reelio."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from time import monotonic

from playwright.sync_api import expect, sync_playwright


def fixture(path):
    # One flash and loud chirp, a secondary burst, then a longer, rising passage.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x303030:s=640x360:r=15:d=135",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=640x360:r=15:d=135",
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=sin(2*PI*330*t)*(0.95*between(t\,13\,13.18)+0.09*between(t\,36\,43)+0.35*(t-77)/16*between(t\,78\,93)):s=16000:d=135",
            "-filter_complex",
            (
                "[0][1]overlay=enable='between(t,36,43)+between(t,78,93)',"
                "drawbox=color=white:t=fill:enable='between(t,13,13.7)'"
            ),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-threads",
            "2",
            "-c:a",
            "aac",
            str(path),
        ],
        check=True,
    )


def plays(video):
    expect(video).to_be_visible(timeout=120_000)
    return video.evaluate("""async v => {
        v.muted = true
        await v.play()
        await new Promise((resolve, reject) => {
          const timer = setTimeout(() => reject(Error('Playback stalled')), 10000)
          v.ontimeupdate = () => {
            if (v.currentTime > .35) { clearTimeout(timer); v.pause(); resolve() }
          }
        })
        return [v.videoWidth, v.videoHeight, v.duration, v.currentTime]
    }""")


def verify(args):
    args.output.mkdir(exist_ok=True, parents=True)
    source = args.dialogue or args.output / "action.mp4"
    if not args.dialogue:
        fixture(source)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=args.chrome, headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 830})
        page = context.new_page()
        page.set_default_timeout(120_000)
        urls = []
        context.on("request", lambda request: urls.append(request.url))
        page.goto(args.origin)
        page.get_by_role("button", name="Generate Shorts").wait_for()
        page.screenshot(path=args.output / "home.png")
        start = monotonic()
        with page.expect_response(lambda r: r.url.endswith("/highlights")) as ranked:
            with page.expect_file_chooser() as chooser:
                page.get_by_role("button", name="Generate Shorts").click()
            chooser.value.set_files(source)
        items = ranked.value.json()["items"]
        assert items, page.locator("main").inner_text()
        ranges = [(c["start_us"] / 1e6, c["end_us"] / 1e6) for c in items]
        print("Ranked", round(monotonic() - start, 2), ranges, flush=True)
        for item in items:
            print(item["score"], item["explanations"][0], item["excerpt"], flush=True)
        assert len(ranges) <= 3
        for i, (a, b) in enumerate(ranges):
            assert all(b <= c or d <= a for c, d in ranges[:i])
        if not args.dialogue:
            assert len(ranges) == 2 and all(not item["excerpt"] for item in items)
            assert ranges[0][0] < 78 and ranges[0][1] > 93
            assert all(not a <= 13 <= b for a, b in ranges)
        shorts = page.locator(".shorts-grid")
        expect(shorts.locator("article")).to_have_count(len(items))
        page.get_by_role("button", name="Cancel", exact=True).wait_for(state="hidden")
        print(
            "Previews ready",
            round(monotonic() - start, 2),
            shorts.inner_text(),
            flush=True,
        )
        page.screenshot(path=args.output / "picks.png")
        for i, (a, b) in enumerate(ranges):
            width, height, duration, played = plays(shorts.locator("video").nth(i))
            print("Played preview", width, height, duration, played, flush=True)
            assert width * 16 == height * 9 and abs(duration - (b - a)) < 0.1
        page.set_viewport_size({"width": 390, "height": 844})
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1366, "height": 830})
        with context.expect_page() as opened:
            shorts.get_by_role("link", name="Open timeline").first.click()
        editor = opened.value
        editor.locator(".track-blocks button[draggable]").first.click()
        editor.screenshot(path=args.output / "timeline.png")
        editor.get_by_role("button", name="Export", exact=True).click()
        tick = monotonic()
        editor.get_by_role("button", name="Export MP4", exact=True).click()
        video = editor.get_by_label("Exported video")
        width, height, duration, played = plays(video)
        print(
            "Played export",
            width,
            height,
            duration,
            played,
            "after",
            round(monotonic() - tick, 2),
            flush=True,
        )
        assert (width, height) == (720, 1280) and abs(
            duration - (ranges[0][1] - ranges[0][0])
        ) < 0.1
        with editor.expect_download() as download:
            editor.get_by_role("link", name="Download MP4").click()
        mp4 = args.output / "short.mp4"
        download.value.save_as(mp4)
        if not args.dialogue:
            # Exercise cancellation on the actual worker, then retry the card export.
            button = shorts.get_by_role("button", name="Export MP4").last
            with page.expect_response(
                lambda r: r.url.endswith("/exports") and r.request.method == "POST"
            ):
                button.click()
            page.get_by_role("button", name="Cancel", exact=True).click()
            expect(page.get_by_text("Export cancelled.", exact=False)).to_be_visible(
                timeout=15000
            )
            button.click()
            expect(shorts.get_by_role("link", name="Download MP4")).to_be_visible(
                timeout=60000
            )
            print("Card export cancelled and retried", flush=True)
            # A second run from the same source should return the finished
            # analysis immediately, including after editing in another tab.
            project = ranked.value.url.split("/projects/")[1].split("/")[0]
            page.get_by_role("button", name="Choose another video").click()
            page.get_by_text("Use a video from a project").click()
            page.get_by_label("Source project").select_option(project)
            with page.expect_response(
                lambda r: r.url.endswith("/highlights/analysis")
            ) as cached:
                page.get_by_role("button", name=source.name, exact=True).click()
            job = cached.value.json()
            assert job["status"] == "succeeded" and job["id"] in ranked.value.url
            expect(shorts.locator("video")).to_have_count(len(items), timeout=15000)
            print("Reused complete analysis", job["completed_chunks"], flush=True)
        assert all(
            "/editor/agents" not in url and "/automation" not in url for url in urls
        )
        browser.close()
    print(
        json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_name,width,height,duration,avg_frame_rate",
                    "-of",
                    "json",
                    mp4,
                ]
            )
        )
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", mp4, "-f", "null", "-"], check=True
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:5173")
    parser.add_argument("--chrome", default=shutil.which("google-chrome"))
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--dialogue", type=Path)
    verify(parser.parse_args())
