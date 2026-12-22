"""Browser acceptance test using real footage on an isolated Reelio instance.

Run npm run build, then backend/.venv/bin/python scripts/verify_automation_templates.py.
"""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright
from verify_workflow import ROOT, instance


def media_check(video, size, fps):
    streams = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-of", "json", "-show_streams", video]
        )
    )["streams"]
    assert sorted(s["codec_type"] for s in streams) == ["audio", "video"]
    picture = next(s for s in streams if s["codec_type"] == "video")
    assert (picture["width"], picture["height"]) == size
    assert picture["r_frame_rate"] == fps
    assert abs(float(streams[0]["duration"]) - float(streams[1]["duration"])) < 0.08
    print(video.name, size, fps, picture["duration"])


def recording(folder):
    path = folder / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=480x270:r=15:d=75",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=75",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            path,
        ],
        check=True,
    )
    subs = folder / "lines.srt"

    def stamp(t):
        return f"00:{t // 60:02d}:{t % 60:02d},000"

    subs.write_text(
        "\n".join(
            f"{n + 1}\n{stamp(t)} --> {stamp(t + 3)}\nA distinct new story about the number {n + 1}.\n"
            for n, t in enumerate(range(0, 72, 4))
        )
    )
    return path, subs


def check(page, api, folder, speech=False):
    calls = []

    def count(req):
        if req.method == "POST" and any(
            req.url.endswith(s)
            for s in ("/analysis", "/highlights", "/shorts", "/media")
        ):
            calls.append(req.url)

    page.on("request", count)
    page.set_default_timeout(20000)

    def wait(predicate, timeout=60):
        end = monotonic() + timeout
        while not predicate():
            if monotonic() > end:
                raise AssertionError("Timed out waiting for production")
            page.wait_for_timeout(200)

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def select(label, value):
        page.get_by_role("combobox", name=label, exact=True).select_option(value)

    def selected():
        return (
            page.get_by_role("link", name="Open in Editor")
            .get_attribute("href")
            .split("/")[1]
        )

    def timeline(id):
        return (
            api.get(f"/api/projects/{id}/timeline/state")
            .raise_for_status()
            .json()["timeline"]
        )

    def playable():
        for fmt in ("vertical", "horizontal"):
            player = page.get_by_label(fmt + " preview", exact=True)
            expect(player).to_be_visible(timeout=90000)
            wait(lambda player=player: player.evaluate("v=>v.readyState>=2"))
        button("Play").click()
        wait(
            lambda: page.get_by_label("vertical preview").evaluate(
                "v=>v.currentTime>.15"
            )
        )
        button("Pause").click()

    page.goto(str(api.base_url))
    with page.expect_file_chooser() as dialog:
        button("Use Classic Blur template").click()
    if speech:
        dialog.value.set_files(ROOT / "frontend/src/assets/clean-podcast.mp4")
        button("Create video").click()
        playable()
        child = selected()
        button("Generate Captions").click()
        wait(
            lambda: timeline(child).get("text") or page.get_by_role("alert").count(),
            timeout=120,
        )
        assert timeline(child).get("text")
        assert len(calls) == 1 and calls[0].endswith(f"/{child}/workflows/media"), calls
        print("Verified local Whisper transcription on selected footage")
        return
    dialog.value.set_files(ROOT / "frontend/src/assets/clean-cut-before.mp4")
    button("Create video").click()
    playable()
    assert "#editor" not in page.url and not calls
    assert timeline(selected())["background"]["mode"] == "blur"
    with page.expect_download(timeout=120000) as result:
        button("Download").click()
    path = folder / "whole.mp4"
    result.value.save_as(path)
    media_check(path, (1080, 1920), "24/1")
    assert not calls
    page.reload()
    path, subs = recording(folder)
    button("Movie Shorts").click()
    page.get_by_label("Local video").set_input_files(path)
    select("Target Shorts", "2")
    select("Maximum (s)", "20")
    select("Captions", "off")
    page.get_by_text("Add subtitles for ranking and captions").click()
    page.get_by_label("Timed transcript").set_input_files(subs)
    expect(page.get_by_label("Vertical layout")).to_have_value("blur")
    button("Generate Shorts").click()
    expect(button("Short 2")).to_be_visible(timeout=120000)
    playable()
    first = selected()
    button("Short 2").click()
    second = selected()
    ids = [first, second]
    cuts = {i: timeline(i)["tracks"] for i in ids}
    assert first != second and all(
        timeline(i)["background"]["mode"] == "blur" for i in ids
    )
    initial = list(calls)
    print("Highlight processing calls", len(initial))
    for n in (1, 2):
        page.get_by_label(f"Select short {n}", exact=True).check()
    button("Generate Captions for Selected").click()
    wait(lambda: all(timeline(i).get("text") for i in ids))
    texts = {i: [c["text"] for c in timeline(i)["text"]] for i in ids}

    def apply(scope, key):
        button(scope).click()
        page.locator(".template-panel .look-picker select").select_option(key)
        page.locator(".template-panel button").filter(has_text="Apply").click()
        expect(page.locator(".template-panel")).to_have_count(0, timeout=15000)

    apply("Change Template", "dynamic-fill")
    assert timeline(first)["background"]["mode"] == "blur"
    assert timeline(second)["background"]["mode"] == "fill"
    apply("Apply Template to Selected", "standstill-source")
    assert all(timeline(i)["background"]["mode"] == "still" for i in ids)
    playable()
    apply("Apply Template to All", "cinematic-blur")
    assert all(timeline(i)["background"]["brightness"] == 0.52 for i in ids)
    button("Quick Customize").click()
    page.locator(".template-panel").get_by_label("Gaussian blur", exact=True).fill("73")
    button("Save customization").click()
    wait(lambda: timeline(second)["background"]["blur"] == 73)
    assert timeline(first)["background"]["blur"] == 68
    for i in ids:
        assert cuts[i] == timeline(i)["tracks"]
        assert [c["text"] for c in timeline(i)["text"]] == texts[i]
    assert calls == initial
    print("Retained cuts and subtitles through single, selected and all changes")
    with page.expect_popup() as new_tab:
        page.get_by_role("link", name="Open in Editor", exact=True).click()
    editor = new_tab.value
    expect(editor.get_by_label("Gaussian blur", exact=True)).to_have_value(
        "73", timeout=20000
    )
    editor.get_by_label("Gaussian blur", exact=True).fill("43")
    wait(lambda: timeline(second)["background"]["blur"] == 43)
    editor.reload()
    expect(editor.get_by_label("Gaussian blur", exact=True)).to_have_value("43")
    editor.close()
    page.bring_to_front()
    button("Quick Customize").click()
    expect(
        page.locator(".template-panel").get_by_label("Gaussian blur", exact=True)
    ).to_have_value("43")
    page.locator(".template-panel").get_by_text("Close", exact=True).click()
    playable()
    with page.expect_download(timeout=180000) as download:
        button("Download All").click()
    archive = folder / "rendered.zip"
    download.value.save_as(archive)
    with ZipFile(archive) as outputs:
        assert len(outputs.namelist()) == 2
        for n, item in enumerate(outputs.namelist()):
            video = folder / f"short-{n}.mp4"
            video.write_bytes(outputs.read(item))
            media_check(video, (720, 1280), "15/1")
    assert calls == initial
    page.reload()
    button("Resume last results").click()
    expect(button("Short 2")).to_be_visible()
    button("Short 2").click()
    assert selected() == second
    assert timeline(second)["background"]["blur"] == 43
    assert calls == initial
    print("Verified synchronization with editor, ZIP download and session recovery")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--speech",
        action="store_true",
        help="Exercise local transcription with a cached Whisper tiny model",
    )
    args = parser.parse_args()
    with (
        TemporaryDirectory() as folder,
        instance(Path(folder)) as (api, _),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page(viewport={"width": 1440, "height": 960})
        errors = []
        page.on("pageerror", errors.append)
        try:
            check(page, api, Path(folder), args.speech)
            assert not errors, errors
        except Exception:
            print(
                errors,
                page.locator("body").inner_text()[-2100:],
                (Path(folder) / "api.log").read_text()[-850:],
            )
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
