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


def mixed_fixture(path, formats=False, portrait=False):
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
        if portrait:
            picture = (
                picture.replace("1920x1080", "540x960")
                .replace("1800", "500")
                .replace("w=120", "w=40")
                .replace("x=900", "x=250")
            )
    synthesize(path, lines, effects, picture)


def spread_fixture(path, count):
    # Alternate sustained motion and a change in vocal delivery. Two reactions
    # coincide with motion. The tenth event lands in the last partial minute.
    duration = count * 20
    lines = []
    reactions = [
        "Amazing! Our team has finally won the championship!",
        "Oh wow! The bridge is opening just in time!",
        "Incredible! The last train is still at the station!",
        "No way! We found a hidden waterfall behind the cave!",
        "Yes! The rocket is climbing straight into the sky!",
    ]
    for index, response in enumerate(reactions[: count // 2]):
        at = 30 + 40 * index
        lines.extend(
            [
                (
                    at - 6,
                    "We have just a few seconds left to see what happens.",
                    0.18,
                    1,
                ),
                (at, response, 0.95, 1.34),
                (at + 4, "I will remember this for a long time.", 0.18, 1),
            ]
        )
    times = [t for t in range(10, duration, 20) if t % 40 == 10 or t in (70, 150)]
    bursts = "+".join(f"between(t,{at - 4},{at + 4})" for at in times)
    picture = (
        f"color=c=0x303030:s=640x360:r=15:d={duration}[bg];"
        f"testsrc2=s=640x360:r=15:d={duration},hue=h=2*t[fg];"
        f"[bg][fg]overlay=enable='{bursts}',"
        "drawtext=text='Stage %{eif\\:floor(t/20)+1\\:d}':x=(w-tw)/2:y=40:fontsize=30:fontcolor=white:box=1:boxcolor=black"
    )
    synthesize(path, lines, f"anullsrc=sample_rate=16000:cl=mono:d={duration}", picture)


def synthesize(path, lines, effects, picture):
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


def check_markers(path, original, start, captions, pillarbox=False):
    import numpy as np

    def decode(*options):
        return subprocess.check_output(
            ["ffmpeg", "-v", "error", "-xerror", "-i", path, *options, "pipe:1"]
        )

    pixels = decode(
        "-an", "-vf", "scale=192:108", "-pix_fmt", "rgb24", "-f", "rawvideo"
    )
    frames = np.frombuffer(pixels, np.uint8).reshape(-1, 108, 192, 3)
    edge = 67 if pillarbox else 2
    if pillarbox:
        assert frames[:, 50, :62].max() < 15 and frames[:, 50, -62:].max() < 15
    left, right = frames[:, 50, edge], frames[:, 50, -edge - 1]
    assert bool((left[:, 0] > 200).all()) == original
    assert bool((right[:, 1] > 200).all()) == original
    white = (frames > 95).all(axis=3)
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
    return pcm, len(frames), white


def wait_for_media(page, condition, arg=None, timeout=15000):
    # Playwright's string polling uses eval, which the packaged editor's CSP blocks.
    deadline = monotonic() + timeout / 1000
    while not page.evaluate(condition, arg):
        if monotonic() > deadline:
            raise AssertionError(f"Media did not become ready: {condition}")
        page.wait_for_timeout(60)


def review_pair(page, shorts, duration):
    videos = shorts.locator("video")
    expect(videos).to_have_count(2, timeout=120_000)
    wait_for_media(
        page,
        "() => Array.from(document.querySelectorAll('.shorts-grid video')).every(v => v.readyState >= 2)",
    )
    values = videos.evaluate_all(
        "vs => vs.map(v => [v.videoWidth, v.videoHeight, v.duration, v.muted])"
    )
    for (w, h, d, m), expected in zip(
        values, [(360, 640, False), (640, 360, True)], strict=True
    ):
        assert d >= 15 and (w, h, m) == expected and abs(d - duration) < 0.1, values
    slider = shorts.get_by_label("Seek short")
    slider.fill("1.2")

    def clocks():
        return videos.evaluate_all(
            "vs => vs.map(v => [v.currentTime, v.paused, v.muted])"
        )

    assert all(abs(t - 1.2) < 0.04 for t, _, _ in clocks())
    shorts.get_by_role("button", name="Play", exact=True).click()
    wait_for_media(
        page, "() => document.querySelector('.shorts-grid video').currentTime > 1.7"
    )
    a, b = clocks()
    assert abs(a[0] - b[0]) < 0.09 and not a[1] and not b[1] and a[2] != b[2], (a, b)
    shorts.get_by_role("button", name="Fullscreen horizontal").click()
    expect(videos.first).not_to_be_visible()
    expect(videos.last).to_be_visible()
    assert all(not paused and t >= a[0] - 0.1 for t, paused, _ in clocks())
    shorts.get_by_role("button", name="Exit fullscreen").click()
    expect(videos.first).to_be_visible()
    assert all(not paused for _, paused, _ in clocks())
    shorts.get_by_role("button", name="Pause", exact=True).click()
    before = clocks()
    assert all(paused for _, paused, _ in before)
    player = shorts.locator(".short-player")
    player.evaluate(
        "el => Object.defineProperty(el,'requestFullscreen',{value:undefined,configurable:true})"
    )
    button = shorts.get_by_role("button", name="Fullscreen vertical")
    button.click()
    expect(videos.last).not_to_be_visible()
    page.keyboard.press("Escape")
    expect(button).to_be_focused()
    expect(videos.last).to_be_visible()
    assert all(paused and abs(t - before[0][0]) < 0.1 for t, paused, _ in clocks())
    player.evaluate("el => delete el.requestFullscreen")
    page.set_viewport_size({"width": 390, "height": 844})
    shorts.get_by_role("tab", name="Horizontal").click()
    expect(videos.first).not_to_be_visible()
    expect(videos.last).to_be_visible()
    assert abs(clocks()[1][0] - before[0][0]) < 0.09
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    shorts.get_by_role("tab", name="Vertical").click()
    assert abs(clocks()[0][0] - before[0][0]) < 0.04
    page.set_viewport_size({"width": 1366, "height": 830})
    print("Synced playback and mobile seek", values, flush=True)


def verify_formats(page, card, item, output, markers=True, portrait=False):
    import numpy as np

    videos = card.locator("video")
    if markers:
        original_urls = videos.evaluate_all("vs => vs.map(v => v.src)")
        pane = card.locator(".short-pane").first

        def changed_preview(old, index=0):
            wait_for_media(
                page,
                "([old,index]) => { const v = document.querySelectorAll('.short-pane')[index].querySelector('video'); return v && v.src !== old && v.readyState >= 2 }",
                arg=[old, index],
                timeout=60000,
            )

        pane.get_by_label("Safe-area guides").check()
        expect(card.locator(".short-guides")).to_be_visible()
        pane.get_by_role("button", name="Fit", exact=True).click()
        changed_preview(original_urls[0])
        assert videos.first.evaluate("v=>v.src") != original_urls[0]
        assert videos.last.evaluate("v=>v.src") == original_urls[1]
        if not portrait:
            fit = videos.first.evaluate("v=>v.src")
            rect = videos.first.bounding_box()
            x, y = rect["x"] + rect["width"] / 2, rect["y"] + rect["height"] / 2
            page.mouse.move(x, y)
            page.mouse.down()
            with page.expect_response(
                lambda r: r.url.endswith("/layouts/vertical")
            ) as changed:
                page.mouse.move(x + 100, y)
                page.mouse.up()
            assert changed.value.json()["layouts"]["vertical"]["x"] < 0.5
            changed_preview(fit)
            saved_url = changed.value.url.split("/shorts/")[0] + "/shorts"
            assert (
                page.request.get(saved_url).json()["items"][0]["layouts"]["vertical"]
                == changed.value.json()["layouts"]["vertical"]
            )
            expect(pane.get_by_label("Safe-area guides")).to_be_checked()
        prior = videos.first.evaluate("v=>v.src")
        pane.get_by_role("button", name="Fill", exact=True).click()
        changed_preview(prior)
        vertical_url = videos.first.evaluate("v=>v.src")
        assert vertical_url != original_urls[1]
        with page.expect_response(
            lambda r: r.url.endswith("/layouts/horizontal")
        ) as saved:
            card.get_by_label("horizontal caption placement").select_option("55")
        changed_preview(original_urls[1], 1)
        assert videos.first.evaluate("v=>v.src") == vertical_url
        url = saved.value.url.split("/shorts/")[0] + "/shorts"
        layouts = page.request.get(url).json()["items"][0]["layouts"]
        assert (
            layouts["vertical"]["framing"] == "fill"
            and layouts["horizontal"]["caption_y"] == 55
        )
        print("Persisted", layouts, flush=True)
    previews = videos.evaluate_all("vs => vs.map(v => v.src)")
    results = []
    for label, size in (
        (
            "Original quality",
            (540, 960) if portrait else (1920, 1080) if markers else (640, 360),
        ),
        ("Export Vertical", (720, 1280)),
        ("Export Horizontal", (1280, 720)),
    ):
        with page.expect_response(
            lambda r: r.url.endswith("/batches") and r.request.method == "POST"
        ) as queued:
            card.get_by_role("button", name=label).click()
        (job,) = queued.value.json()["items"]
        assert job["format"] == (
            label.split()[0 if label == "Original quality" else 1].lower()
        )
        link = card.get_by_role(
            "link", name="Download " + label.removeprefix("Export ")
        )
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
        assert duration >= 15 and (width, height) == size
        assert abs(duration - (item["end_us"] - item["start_us"]) / 1e6) < 1 / 30
        if markers:
            fmt = job["format"]
            options = (
                fmt != "vertical" or portrait,
                item["start_us"] / 1e6,
                bool(item["excerpt"]),
                portrait and fmt == "horizontal",
            )
            pcm, frames, mask = check_markers(path, *options)
            if fmt != "original":
                preview = output / (fmt + "-preview.mp4")
                preview.write_bytes(
                    page.request.get(previews[int(fmt == "horizontal")]).body()
                )
                audio, count, sample = check_markers(preview, *options)
                assert frames == count and pcm == audio
                assert item["excerpt"], "Fixture requires local transcription"
                for m in (mask, sample):
                    bottom = np.where(m[:, 40:, :])[1].max() + 40
                    assert abs(bottom - (59 if fmt == "horizontal" else 85)) < 6, bottom
                assert np.mean(mask != sample) < 0.005
        else:
            subprocess.run(
                ["ffmpeg", "-v", "error", "-xerror", "-i", path, "-f", "null", "-"],
                check=True,
            )
            pcm = subprocess.check_output(
                ["ffmpeg", "-v", "error", "-i", path, "-vn", "-f", "s16le", "-"]
            )
            assert pcm
            frames = round(duration * 30)
        results.append((job, path, pcm, frames))
    first = results[0]
    for second in results[1:]:
        assert first[0]["project_id"] == second[0]["project_id"]
        assert first[0]["revision"] == second[0]["revision"]
        assert first[1] != second[1] and first[2:] == second[2:]
    page.screenshot(path=output / "downloads.png", full_page=True)


def verify(args):
    args.output.mkdir(exist_ok=True, parents=True)
    args.formats |= args.portrait
    source = args.dialogue or args.output / "action.mp4"
    if args.ten or args.few:
        source = args.output / ("ten.mp4" if args.ten else "few.mp4")
        spread_fixture(source, 10 if args.ten else 2)
    elif args.mixed or args.formats:
        source = args.output / ("formats.mp4" if args.formats else "mixed.mp4")
        mixed_fixture(source, formats=args.formats, portrait=args.portrait)
    elif not args.dialogue:
        fixture(source)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=args.chrome, headless=True)
        context = browser.new_context(viewport={"width": 1366, "height": 830})
        page = context.new_page()
        page.set_default_timeout(45_000)
        urls = []
        context.on("request", lambda request: urls.append(request.url))
        page.goto(args.origin)
        page.get_by_role("button", name="Anime Shorts", exact=True).wait_for()
        page.screenshot(path=args.output / "home.png")
        for category in ("Anime", "Movie", "eSports", "Podcast"):
            page.get_by_role("button", name=category + " Shorts", exact=True).click()
            if category != "Podcast":
                page.get_by_role("button", name="All categories").click()
        start = monotonic()
        with page.expect_file_chooser() as chooser:
            page.get_by_role("button", name="Upload a video").click()
        chooser.value.set_files(source)
        page.get_by_role("button", name="Pick for me").click()
        expect(
            page.locator(".template-grid button:enabled[aria-pressed=true]")
        ).to_have_count(1)
        page.get_by_role("button", name="Clean Captions").click()
        if args.few:
            page.get_by_label("Vertical camera").select_option("action")
        page.get_by_role(
            "radio", name="Voice reactions" if args.mixed else "Auto"
        ).check()
        with page.expect_response(lambda r: r.url.endswith("/highlights")) as ranked:
            page.get_by_role("button", name="Generate Shorts").click()
        items = ranked.value.json()["items"]
        assert items, page.locator("main").inner_text()
        ranges = [(c["start_us"] / 1e6, c["end_us"] / 1e6) for c in items]
        print("Ranked", round(monotonic() - start, 2), ranges, flush=True)
        for item in items:
            print(item["score"], item["explanations"][0], item["excerpt"], flush=True)
        assert len(ranges) <= ranked.value.json()["target"] == 10
        (args.output / "picks.json").write_text(
            json.dumps(ranked.value.json(), indent=2)
        )
        for i, (a, b) in enumerate(ranges):
            assert b - a >= 15
            for j, (c, d) in enumerate(ranges[:i]):
                # Only setup/aftermath can overlap. Check independent payoffs.
                if b > c and d > a:
                    assert min(b, d) - max(a, c) <= 5
                    assert not c <= items[i]["moment_us"] / 1e6 < d
                    assert not a <= items[j]["moment_us"] / 1e6 < b
        if args.ten or args.few:
            expected = 10 if args.ten else 2
            assert len(ranges) == expected
            for index in range(expected):
                at = 10 + index * 20
                (match,) = [item for item, (a, b) in zip(items, ranges) if a < at < b]
                if index % 2:
                    assert match["components"]["voice_impact"] > 0.5
                else:
                    assert match["components"]["visual"] > 0.08
            if args.ten:
                assert any(
                    "Motion peaks near" in item["explanations"][0] for item in items
                )
            else:
                assert ranked.value.json()["reason"]
                expect(
                    page.get_by_text("Found 2 of 10 distinct moments.", exact=False)
                ).to_be_visible()
        elif args.mixed:
            assert len(ranges) == 1
            assert 49 <= ranges[0][0] <= 54.25 and ranges[0][1] >= 66.7
            assert items[0]["components"]["voice_impact"] > 0
        elif not args.dialogue and not args.formats:
            assert len(ranges) == 2 and all(not item["excerpt"] for item in items)
            assert ranges[0][0] < 78 and ranges[0][1] > 93
            assert all(not a <= 13 <= b for a, b in ranges)
        shorts = page.locator(".shorts-workspace")
        choices = shorts.locator(".short-list button[aria-pressed]")
        expect(choices).to_have_count(len(items), timeout=60000)
        for i, (a, b) in enumerate(ranges):
            choices.nth(i).click()
            expect(choices.nth(i)).to_have_attribute("aria-pressed", "true")
            review_pair(page, shorts, b - a)
        assert all(
            shorts.locator(".short-list img").evaluate_all(
                "imgs => imgs.map(i=>i.naturalWidth>0)"
            )
        )
        page.screenshot(path=args.output / "picks.png")
        if not args.ten:
            choices.first.click()
            expect(shorts.locator("video")).to_have_count(2, timeout=60000)
        if args.ten or args.few:
            if args.few:
                shorts.get_by_label("Swap candidate").select_option(items[1]["id"])
                expect(shorts.locator(".short-range")).to_have_text(
                    choices.first.locator("small").first.evaluate(
                        "el=>'Source '+el.textContent"
                    )
                )
                shorts.get_by_role("button", name="Reject", exact=True).click()
                expect(shorts.get_by_label("Select short 1")).to_be_disabled()
                shorts.get_by_role("button", name="Approve", exact=True).click()
                expect(shorts.get_by_role("button", name="Approved")).to_be_visible()
                shorts.get_by_label("Select short 1").check()
                shorts.get_by_label("Select short 2").check()
                page.get_by_role("button", name="Export selected · both").click()
                expect(page.locator(".shorts-actions a[download]")).to_have_count(
                    4, timeout=180000
                )
                print("Swapped, rejected, approved and exported both pairs", flush=True)
            if args.ten:
                card = shorts.locator(".production-actions")
                with context.expect_page() as opened:
                    card.get_by_role("link", name="Open in Editor").click()
                editor = opened.value
                editor.locator(".track-blocks button[draggable]").first.click()
                expect(
                    editor.get_by_label("Source start (s)", exact=True)
                ).to_be_visible()
                editor.screenshot(path=args.output / "timeline.png")
                editor.close()
                verify_formats(page, card, items[-1], args.output, markers=False)
            assert all(
                "/editor/agents" not in url and "/automation" not in url for url in urls
            )
            browser.close()
            return
        if args.formats:
            assert not any(url.endswith("/batches") for url in urls)
            verify_formats(
                page,
                shorts.locator("article").first,
                items[0],
                args.output,
                portrait=args.portrait,
            )
            assert sum(url.endswith("/batches") for url in urls) == 3
            shorts.get_by_role("button", name="Approve", exact=True).click()
            title = shorts.get_by_label("Title", exact=True)
            assert title.input_value()
            title.fill("Edited highlight")
            shorts.get_by_label("Description").fill("Local test description")
            shorts.get_by_role("button", name="Save metadata").click()
            expect(shorts.get_by_text("Saved locally")).to_be_visible()
            shorts.get_by_label("Seek short").fill("1.5")
            shorts.get_by_role("button", name="Use current frame as thumbnail").click()
            expect(shorts.get_by_text("Thumbnail at 1.50 s")).to_be_visible()
            wait_for_media(
                page,
                """() => {
                const images=document.querySelectorAll('.short-metadata img')
                return images.length===3 && [...images].every(i=>i.naturalWidth>0)
            }""",
            )
            page.once("dialog", lambda dialog: dialog.dismiss())
            shorts.get_by_role("button", name="Upload vertical privately").click()
            assert not any(url.endswith("/youtube") for url in urls)
            page.screenshot(path=args.output / "metadata.png", full_page=True)
            print(
                "Saved metadata and three thumbnail variants, cancelled before upload",
                flush=True,
            )
            shorts.get_by_role("button", name="Edit", exact=True).click()
            start, end = ranges[0]
            shorts.get_by_label("Start (s)", exact=True).fill(
                str(round(start + 0.1, 3))
            )
            shorts.get_by_label("End (s)", exact=True).fill(str(round(end - 0.1, 3)))
            shorts.get_by_label("Caption at").first.fill("Corrected caption")
            with page.expect_response(lambda r: r.url.endswith("/edit")) as edited:
                shorts.get_by_role("button", name="Save edits").click()
            assert edited.value.ok, edited.value.text()
            expect(shorts.locator(".short-edit")).to_have_count(0)
            review_pair(page, shorts, end - start - 0.2)
            shorts.get_by_role("button", name="Edit", exact=True).click()
            expect(shorts.get_by_label("Caption at").first).to_have_value(
                "Corrected caption"
            )
            print("Trim and correction saved", flush=True)
            project = ranked.value.url.split("/projects/")[1].split("/")[0]
            old_urls = shorts.locator("video").evaluate_all("vs => vs.map(v => v.src)")
            page.reload()
            page.get_by_role("button", name="Podcast Shorts").click()
            page.get_by_text("Use a video from a project").click()
            page.get_by_label("Source project").select_option(project)
            with page.expect_response(
                lambda r: r.url.endswith("/highlights/analysis")
            ) as cached:
                page.get_by_role("button", name=source.name, exact=True).click()
                page.get_by_role("radio", name="Auto").check()
                page.get_by_role("button", name="Generate Shorts").click()
            assert cached.value.json()["status"] == "succeeded"
            expect(shorts.locator("video")).to_have_count(2, timeout=30000)
            assert (
                shorts.locator("video").evaluate_all("vs => vs.map(v => v.src)")
                == old_urls
            )
            expect(shorts.get_by_label("horizontal caption placement")).to_have_value(
                "55"
            )
            expect(
                shorts.locator(".short-pane").first.get_by_role(
                    "button", name="Fill", exact=True
                )
            ).to_have_attribute("aria-pressed", "true")
            print("Reopened saved revision and reused both previews", flush=True)
            return
        with context.expect_page() as opened:
            shorts.get_by_role("link", name="Open in Editor").first.click()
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
            expect(shorts.locator("video")).to_have_count(2, timeout=60000)
            page.screenshot(path=args.output / "auto.png")
        elif not args.dialogue:
            # Exercise cancellation on the actual worker, then retry the card export.
            page.bring_to_front()
            button = shorts.get_by_role("button", name="Export Vertical").last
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
            expect(shorts.get_by_role("link", name="Download Vertical")).to_be_visible(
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
                page.get_by_role("radio", name="Auto").check()
                page.get_by_role("button", name="Generate Shorts").click()
            job = cached.value.json()
            assert job["status"] == "succeeded" and job["id"] in ranked.value.url
            expect(shorts.locator("video")).to_have_count(2, timeout=15000)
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
    source.add_argument("--portrait", action="store_true")
    source.add_argument("--dialogue", type=Path)
    source.add_argument(
        "--ten",
        action="store_true",
        help="Check ten mixed moments and both exports of the last card.",
    )
    source.add_argument(
        "--few",
        action="store_true",
        help="Check a short recording with only two moments.",
    )
    source.add_argument(
        "--formats", action="store_true", help="Verify both exports of a 1080p draft."
    )
    source.add_argument(
        "--mixed",
        action="store_true",
        help="Generate the offline reaction fixture with FFmpeg flite.",
    )
    verify(parser.parse_args())
