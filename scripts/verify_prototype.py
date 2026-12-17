"""Run the manual workflow on an isolated Reelio instance and an authorized 13s+ video."""

import argparse
import json
import subprocess
from pathlib import Path
from time import monotonic

from playwright.sync_api import expect, sync_playwright


def measure(path, width, height):
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames,start_time,duration",
                "-of",
                "json",
                path,
            ]
        )
    )
    video, audio = probe["streams"]
    assert video["codec_name"] == "h264" and audio["codec_name"] == "aac"
    assert (video["width"], video["height"]) == (width, height)
    assert video["avg_frame_rate"] == "30/1" and int(video["nb_frames"]) == 360
    for stream in (video, audio):
        assert float(stream["start_time"]) == 0
        assert abs(float(stream["duration"]) - 12) < 1 / 30
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "1",
            "-i",
            path,
            "-f",
            "null",
            "-",
        ],
        check=True,
    )
    return probe


def verify(url, chrome, output, source):
    output.mkdir(parents=True, exist_ok=True)
    evidence = {}
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=chrome, headless=True)
        page = browser.new_page(viewport={"width": 1366, "height": 768})
        errors = []
        page.on("pageerror", lambda error: errors.append(str(error)))

        def button(name):
            return page.get_by_role("button", name=name, exact=True)

        def capture(name):
            assert page.evaluate("""() => document.documentElement.scrollWidth <= innerWidth &&
                document.documentElement.scrollHeight <= innerHeight &&
                [...document.querySelectorAll('.editor-inspector,.editor-library,.clipping-main')].every(
                  panel => panel.scrollWidth <= panel.clientWidth + 1
                )"""), name
            page.screenshot(path=output / f"{name}.png", animations="disabled")

        page.goto(url + "/#editor")
        expect(button("Import media")).to_be_enabled()
        page.get_by_label("Media file", exact=True).set_input_files(source)
        clip = page.locator(".track-blocks button").first
        expect(clip).to_be_visible(timeout=30000)
        project = page.get_by_label("Open project").input_value()
        assert project and page.url.endswith("/" + project)
        evidence["project"] = project
        page.reload()
        expect(clip).to_be_visible()
        button("Play").click()
        page.wait_for_function(
            "() => document.querySelector('.program video').currentTime > .25"
        )
        button("Pause").click()
        clip.click()
        start = page.get_by_label("Source start (s)", exact=True)
        start.fill("1")
        page.get_by_label("Source end (s)", exact=True).fill("13")
        button("Trim").click()
        expect(page.get_by_text("0 / 12 s", exact=True)).to_be_visible()
        button("Undo").click()
        expect(start).to_have_value("0")
        button("Redo").click()
        expect(start).to_have_value("1")
        page.wait_for_function(
            "() => document.querySelector('.program video').readyState >= 2"
        )
        capture("trim")
        button("Intelligent clipping").click()
        page.get_by_text("Short-form templates", exact=True).click()
        expect(page.get_by_text("13 of 13 templates")).to_be_visible()
        expect(page.locator(".short-form-examples video")).to_have_count(13)
        page.get_by_label("Find a template").fill("recap")
        button("Use Recap Montage").click()
        expect(button("Use Recap Montage")).to_have_attribute("aria-pressed", "true")
        button("Clear filters").click()
        page.locator("details", has_text="Short-form templates").first.evaluate(
            "el => el.scrollIntoView({block:'start',behavior:'instant'})"
        )
        capture("gallery")
        button("Back to editor").click()
        expect(clip).to_be_visible()
        for kind, action, size in [
            ("preview", "Render preview", (640, 360)),
            ("export", "Export MP4", (1920, 1080)),
        ]:
            if button("Export").get_attribute("aria-expanded") != "true":
                button("Export").click()
            started = monotonic()
            button(action).click()
            if kind == "export":
                expect(button("Cancel export")).to_be_visible()
                edit_start = monotonic()
                button("Undo").click()
                expect(button("Redo")).to_be_enabled()
                button("Redo").click()
                expect(button("Redo")).to_be_disabled()
                expect(button("Undo")).to_be_enabled()
                evidence["undo_redo_ms"] = round((monotonic() - edit_start) * 1000)
                expect(button("Cancel export")).to_be_visible()
                capture("rendering")
            link = page.locator(f'a[download="reelio-{kind}.mp4"]')
            expect(link).to_be_visible(timeout=120000)
            if kind == "export":
                expect(link).to_contain_text("revision")
            elapsed = round(monotonic() - started, 2)
            response = page.request.get(url + link.get_attribute("href"))
            assert response.ok
            target = output / f"{kind}.mp4"
            target.write_bytes(response.body())
            evidence[kind] = {"seconds": elapsed, **measure(target, *size)}
        assert not errors, errors
        capture("export")
        browser.close()
    (output / "verification.json").write_text(json.dumps(evidence, indent=2) + "\n")
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("chrome")
    parser.add_argument("output", type=Path)
    parser.add_argument("source", type=Path)
    args = parser.parse_args()
    verify(args.url, args.chrome, args.output, args.source)
