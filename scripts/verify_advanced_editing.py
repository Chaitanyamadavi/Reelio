"""Exercise local Phase 6 production in Chrome. Run after npm run build."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from zipfile import ZipFile

from playwright.sync_api import expect, sync_playwright
from verify_automation_templates import media_check, recording
from verify_workflow import ROOT, instance


def check(page, api, folder):
    source = folder / "rally.mp4"
    music = folder / "beats.wav"
    subs = folder / "ending.srt"
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=480x270:duration=9:rate=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=620:duration=9",
            "-threads",
            "2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            source,
        ],
        check=True,
    )
    subprocess.run(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=0.55*sin(2*PI*250*t)*lt(mod(t\,0.5)\,0.06):s=48000:d=9",
            music,
        ],
        check=True,
    )
    subs.write_text("1\n00:00:08,050 --> 00:00:08,900\nFinish line\n")

    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def select(label, value):
        page.get_by_role("combobox", name=label, exact=True).select_option(value)

    def state():
        return (
            api.get(f"/api/projects/{child}/timeline/state")
            .raise_for_status()
            .json()["timeline"]
        )

    def ready(label):
        player = page.get_by_label(label, exact=True)
        expect(player).to_be_visible(timeout=90000)
        player.scroll_into_view_if_needed()
        page.wait_for_function(
            "v=>v.readyState>=2", arg=player.element_handle(), timeout=15000
        )

    page.goto(str(api.base_url))
    with page.expect_file_chooser() as dialog:
        button("Use Classic Blur template").click()
    dialog.value.set_files(source)
    select("Vertical resolution", "720")
    select("Editing intensity", "aggressive")
    page.get_by_text("Timing, motion and sound").click()
    select("Transitions", "off")
    page.get_by_label("Stabilize footage").check()
    page.get_by_label("Soundtrack", exact=True).set_input_files(music)
    expect(button("Remove linked soundtrack")).to_be_visible()
    page.get_by_text("Add subtitles for ranking and captions").click()
    page.get_by_label("Timed transcript").set_input_files(subs)
    button("Create video").click()
    ready("vertical preview")
    child = (
        page.get_by_role("link", name="Open in Editor")
        .get_attribute("href")
        .split("/")[1]
    )
    original = state()
    result = original["production"]
    assert result["beat_cuts_us"] == [2_000_000, 4_000_000, 6_000_000, 8_000_000], (
        result
    )
    assert result["ramps"] and original["background"]["mode"] == "blur"
    assert (
        original["audio"]["ducking"]
        and original["text"][0]["style"]["animation"] == "slide"
    )
    assert any(
        p["rotation"] for camera in original["camera"] for p in camera["keyframes"]
    )
    print("Verified onsets, camera motion, retiming, typography and audio mix")
    expect(button("Show horizontal preview")).to_be_visible()
    ready("before preview")
    page.get_by_label("Seek short").fill("3.0")
    button("Play").click()
    page.wait_for_function(
        "()=>[...document.querySelectorAll('.short-player video')].every(v=>v.currentTime>3.4&&!v.paused)"
    )
    button("Pause").click()
    times = page.locator(".short-player video").evaluate_all(
        "vs=>vs.map(v=>v.currentTime)"
    )
    assert len(times) == 2 and abs(times[0] - times[1]) < 0.15, times
    page.get_by_label("Listen to source audio").check()
    button("Play").click()
    page.wait_for_function(
        "()=>[...document.querySelectorAll('.short-player video')].every(v=>!v.paused)"
    )
    assert page.locator(".short-player video").evaluate_all(
        "vs=>vs.map(v=>v.muted)"
    ) == [True, False]
    button("Pause").click()
    button("Undo last edit").click()
    expect(button("Redo last edit")).to_be_visible()
    assert not state().get("production")
    button("Redo last edit").click()
    expect(button("Undo last edit")).to_be_visible()
    assert state() == original
    print("Verified synchronized comparison, audio switching, undo and redo")
    ready("vertical preview")
    with page.expect_download(timeout=180000) as download:
        button("Download").click()
    output = folder / "export.mp4"
    download.value.save_as(output)
    media_check(output, (720, 1280), "24/1")
    info = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-of", "json", "-show_streams", output]
        )
    )
    assert (
        int(next(i for i in info["streams"] if i["codec_type"] == "video")["nb_frames"])
        == 216
    )
    assert "#editor" not in page.url


def check_batch(page, api, folder):
    def button(label):
        return page.get_by_role("button", name=label, exact=True)

    def selected():
        return (
            page.get_by_role("link", name="Open in Editor")
            .get_attribute("href")
            .split("/")[1]
        )

    def timeline(child):
        return (
            api.get(f"/api/projects/{child}/timeline/state")
            .raise_for_status()
            .json()["timeline"]
        )

    path, subs = recording(folder)
    page.reload()
    button("Movie Shorts").click()
    page.get_by_label("Local video").set_input_files(path)
    for label, value in [
        ("Target Shorts", "2"),
        ("Maximum (s)", "20"),
        ("Captions", "off"),
        ("Editing intensity", "balanced"),
    ]:
        page.get_by_role("combobox", name=label, exact=True).select_option(value)
    page.get_by_text("Add subtitles for ranking and captions").click()
    page.get_by_label("Timed transcript").set_input_files(subs)
    button("Generate Shorts").click()
    expect(button("Short 2")).to_be_visible(timeout=120000)
    first = selected()
    button("Short 2").click()
    ids = [first, selected()]
    assert len(set(ids)) == 2
    cuts = {i: timeline(i)["tracks"] for i in ids}
    assert all(
        timeline(i)["production"]["recipe"]["intensity"] == "balanced" for i in ids
    )
    button("Apply Template to All").click()
    panel = page.locator(".template-panel")
    panel.locator(".look-picker select").select_option("dynamic-fill")
    panel.get_by_role("combobox", name="Editing intensity", exact=True).select_option(
        "minimal"
    )
    button("Apply to 2 videos").click()
    expect(panel).to_have_count(0, timeout=30000)
    for child in ids:
        edited = timeline(child)
        assert edited["production"]["recipe"]["intensity"] == "minimal"
        assert edited["background"]["mode"] == "fill"
        assert edited["tracks"] == cuts[child]
    print("Verified two balanced highlights and batch recipe replacement")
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


def check_footage(page, folder):
    page.reload()
    with page.expect_file_chooser() as dialog:
        page.get_by_role("button", name="Use Classic Blur template", exact=True).click()
    dialog.value.set_files(ROOT / "frontend/src/assets/clean-cut-before.mp4")
    page.get_by_role("combobox", name="Vertical resolution", exact=True).select_option(
        "720"
    )
    page.get_by_role("combobox", name="Editing intensity", exact=True).select_option(
        "cinematic"
    )
    page.get_by_role("button", name="Create video", exact=True).click()
    expect(page.get_by_label("vertical preview", exact=True)).to_be_visible(
        timeout=120000
    )
    with page.expect_download(timeout=180000) as download:
        page.get_by_role("button", name="Download", exact=True).click()
    video = folder / "cinematic.mp4"
    download.value.save_as(video)
    media_check(video, (720, 1280), "24/1")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", video, "-f", "null", "-"], check=True
    )


def main():
    with (
        TemporaryDirectory() as directory,
        instance(Path(directory)) as (api, _),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(executable_path=shutil.which("google-chrome"))
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        errors = []
        page.on("pageerror", errors.append)
        start = monotonic()
        try:
            check(page, api, Path(directory))
            check_batch(page, api, Path(directory))
            check_footage(page, Path(directory))
            assert not errors, errors
            print(f"Verified automated export in {monotonic() - start:.1f}s")
        except Exception:
            print(
                errors,
                page.locator("body").inner_text()[-1700:],
                (Path(directory) / "api.log").read_text()[-750:],
            )
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
