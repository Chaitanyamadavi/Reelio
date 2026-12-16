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


def mixed_fixture(path, formats=False):
    # Speech at normal volume, a louder electronic effect, then the setup,
    # raised voice across a minute boundary, and a return to normal delivery.
    lines = [
        (4, "Why is the timer so short?", 0.19, 1),
        (
            7,
            "Because the clock starts as soon as we open the door. We have twenty seconds to finish.",
            0.19,
            1,
        ),
        (46, "There are two more chances to get across the bridge.", 0.19, 1),
        (
            54,
            "Watch the timer. We have one second left to reach the other side.",
            0.19,
            1,
        ),
        (
            59,
            "Oh wow! No way! We made it! We actually made it across the bridge!",
            0.94,
            1.34,
        ),
        (64, "That was the closest finish we have ever had.", 0.19, 1),
    ]
    picture = "color=c=navy:s=640x360:r=15:d=84"
    effects = r"aevalsrc=(.52*sin(2*PI*440*t)+.35*sin(2*PI*880*t)+.1*sin(2*PI*1320*t))*between(t\,32\,34)+.85*(2*random(0)-1)*between(t\,34\,34.4):s=16000:d=84"
    if formats:
        lines = lines[:2]
        pulses = r"between(t\,6.4\,6.55)+between(t\,9.4\,9.55)"
        effects = rf"aevalsrc=.15*sin(2*PI*1600*t)*({pulses}):s=16000:d=16"
        picture = (
            "color=c=navy:s=1920x1080:r=30:d=16,"
            "drawbox=x=0:w=120:h=ih:c=red:t=fill,"
            "drawbox=x=1800:w=120:h=ih:c=lime:t=fill,"
            f"drawbox=x=900:y=120:w=120:h=180:c=white:t=fill:enable={pulses}"
        )
    inputs = []
    filters = []
    for i, (at, text, volume, ratio) in enumerate(lines):
        inputs.extend(["-f", "lavfi", "-i", f"flite=text='{text}':voice=slt"])
        filters.append(
            f"[{i}:a]aresample=16000,asetrate={int(16000 * ratio)},aresample=16000,volume={volume},adelay={at * 1000}[a{i}]"
        )
    inputs.extend(["-f", "lavfi", "-i", effects])
    filters.append(
        "".join(f"[a{i}]" for i in range(len(lines)))
        + f"[{len(lines)}:a]amix=inputs={len(lines) + 1}:normalize=0"
    )
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-y",
            *inputs,
            "-f",
            "lavfi",
            "-i",
            picture,
            "-filter_complex",
            ";".join(filters),
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            path,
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


def check_markers(path, original, start, captions):
    import numpy as np

    def decode(*options):
        return subprocess.check_output(
            ["ffmpeg", "-v", "error", "-xerror", "-i", path, *options, "pipe:1"]
        )

    pixels = decode(
        "-an", "-vf", "scale=192:108", "-pix_fmt", "rgb24", "-f", "rawvideo"
    )
    frames = np.frombuffer(pixels, np.uint8).reshape(-1, 108, 192, 3)
    left, right = frames[:, 50, 2], frames[:, 50, -3]
    assert bool((left[:, 0] > 200).all()) == original
    assert bool((right[:, 1] > 200).all()) == original
    white = (frames > 145).all(axis=3)
    if captions:
        assert white[:, 50:95].any(), "Missing burned-in captions"
    pcm = decode("-vn", "-ar", "16000", "-ac", "1", "-f", "s16le")
    samples = np.frombuffer(pcm, "<i2")
    # 1.6 kHz is bin 16 in each 10 ms window. Compare the pulse onset with
    # the center flash and with the source clock, allowing one output frame.
    windows = samples[: len(samples) // 160 * 160].reshape(-1, 160)
    tone = abs(np.fft.rfft(windows)[:, 16])
    for when in (6.4, 9.4):
        expected = when - start
        flashes = np.flatnonzero(white[:, 20, 96]) / 30
        beeps = np.flatnonzero(tone > tone.max() * 0.5) / 100
        flash = min(t for t in flashes if t > expected - 0.3)
        beep = min(t for t in beeps if t > expected - 0.3)
        print(path.name, "Expected", expected, "Flash", flash, "Tone", beep, flush=True)
        assert (
            max(abs(flash - expected), abs(beep - expected), abs(beep - flash))
            <= 1 / 30 + 0.005
        )
    return pcm, len(frames)


def verify_formats(page, card, item, output):
    results = []
    for label, size in (
        ("Original quality", (1920, 1080)),
        ("Vertical Short", (720, 1280)),
    ):
        with page.expect_response(
            lambda r: r.url.endswith("/batches") and r.request.method == "POST"
        ) as queued:
            card.get_by_role("button", name=label).click()
        (job,) = queued.value.json()["items"]
        assert job["format"] == (
            "original" if label == "Original quality" else "vertical"
        )
        link = card.get_by_role("link", name="Download " + label)
        expect(link).to_be_visible(timeout=120_000)
        with page.expect_download() as download:
            link.click()
        path = output / download.value.suggested_filename
        download.value.save_as(path)
        player = page.context.new_page()
        player.goto(page.url.split("/#", 1)[0].rstrip("/") + link.get_attribute("href"))
        width, height, duration, played = plays(player.locator("video"))
        print("Played", path.name, width, height, duration, played, flush=True)
        player.close()
        assert (width, height) == size
        assert abs(duration - (item["end_us"] - item["start_us"]) / 1e6) < 1 / 30
        pcm, frames = check_markers(
            path, width == 1920, item["start_us"] / 1e6, bool(item["excerpt"])
        )
        results.append((job, path, pcm, frames))
    first, second = results
    assert first[0]["project_id"] == second[0]["project_id"]
    assert first[0]["revision"] == second[0]["revision"]
    assert first[1] != second[1] and first[2:] == second[2:]
    page.screenshot(path=output / "downloads.png", full_page=True)


def verify(args):
    args.output.mkdir(exist_ok=True, parents=True)
    source = args.dialogue or args.output / "action.mp4"
    if args.mixed or args.formats:
        source = args.output / ("formats.mp4" if args.formats else "mixed.mp4")
        mixed_fixture(source, formats=args.formats)
    elif not args.dialogue:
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
        if args.mixed:
            page.get_by_role("radio", name="Voice reactions").check()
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
        if args.mixed:
            assert len(ranges) == 1
            assert 49 <= ranges[0][0] <= 54.25 and ranges[0][1] >= 66.7
            assert items[0]["components"]["voice_impact"] > 0
        elif not args.dialogue and not args.formats:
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
        if args.formats:
            assert not any(url.endswith("/batches") for url in urls)
            verify_formats(page, shorts.locator("article").first, items[0], args.output)
            assert sum(url.endswith("/batches") for url in urls) == 2
            return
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
        if args.mixed:
            with page.expect_response(lambda r: r.url.endswith("/highlights")) as auto:
                page.get_by_role("button", name="Run Auto").click()
            assert auto.value.url == ranked.value.url
            picks = auto.value.json()["items"]
            for item in picks:
                print(
                    "Auto",
                    item["start_us"] / 1e6,
                    item["end_us"] / 1e6,
                    item["score"],
                    item["explanations"][0],
                    item["excerpt"],
                    flush=True,
                )
            assert picks[0]["id"] == items[0]["id"]
            assert len(picks) == 2
            assert picks[1]["start_us"] <= 4e6 and picks[1]["end_us"] >= 11e6
            assert picks[1]["end_us"] <= picks[0]["start_us"]
            assert "voice_impact" not in picks[1]["components"]
            assert all(
                item["end_us"] <= 32e6 or item["start_us"] >= 34.4e6 for item in picks
            )
            assert (
                sum(item["start_us"] < 62e6 and item["end_us"] > 59e6 for item in picks)
                == 1
            )
            expect(shorts.locator("video")).to_have_count(len(picks), timeout=60000)
            page.screenshot(path=args.output / "auto.png")
        elif not args.dialogue:
            # Exercise cancellation on the actual worker, then retry the card export.
            page.bring_to_front()
            button = shorts.get_by_role("button", name="Vertical Short").last
            with page.expect_response(
                lambda r: r.url.endswith("/batches") and r.request.method == "POST"
            ):
                button.click()
            with page.expect_response(lambda r: r.url.endswith("/cancel")) as cancelled:
                page.get_by_role("button", name="Cancel", exact=True).click()
            assert cancelled.value.json()["items"][0]["status"] == "cancelled"
            expect(page.get_by_text("Export cancelled.", exact=False)).to_be_visible(
                timeout=15000
            )
            button.click()
            expect(
                shorts.get_by_role("link", name="Download Vertical Short")
            ).to_be_visible(timeout=60000)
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
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--dialogue", type=Path)
    source.add_argument(
        "--formats", action="store_true", help="Verify both exports of a 1080p draft."
    )
    source.add_argument(
        "--mixed",
        action="store_true",
        help="Generate the offline reaction fixture with FFmpeg flite.",
    )
    verify(parser.parse_args())
