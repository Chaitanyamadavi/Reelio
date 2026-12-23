"""Build the frontend first. Exercise the studio on a disposable local project."""

import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_workflow import instance


def verify(page, api):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.set_default_timeout(15000)

    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    page.goto(str(api.base_url))
    button("Create Video").click()
    page.locator('a[href="#generate/new/text"]').click()
    page.get_by_label("Production name").fill("Short film")
    page.get_by_label("On-screen text").fill("Part one")
    page.get_by_label("Seconds", exact=True).fill("1")
    button("Add scene").click()
    page.get_by_label("On-screen text").last.fill("Part two")
    page.get_by_role("button", name=re.compile("^Generate storyboard")).click()
    button("Add to timeline").wait_for(timeout=90000)
    first = page.get_by_label("Scene 1 result")
    second = page.get_by_label("Scene 2 result")
    before = [item.get_attribute("src") for item in (first, second)]
    first.evaluate("v => v.play()")
    page.wait_for_function("document.querySelector('.gen-take video').currentTime > 0")
    button("Add to timeline").click()
    button("Export timeline").wait_for()
    page.get_by_label("On-screen text").first.fill("New opening")
    page.get_by_role("button", name=re.compile("^Regenerate scene 1")).click()
    button("Replace regenerated scenes").wait_for(timeout=90000)
    assert first.get_attribute("src") != before[0]
    assert second.get_attribute("src") == before[1]
    button("Replace regenerated scenes").click()
    button("Export timeline").click()
    result = page.get_by_label("Finished video")
    result.wait_for(timeout=90000)
    result.evaluate("v => v.play()")
    assert result.evaluate("v => [v.videoWidth, v.videoHeight, v.duration]") == [
        1280,
        720,
        2,
    ]
    history = page.get_by_label("Generation history")
    run = history.input_value()
    page.reload()
    expect(history).to_have_value(run)
    history.select_option("")
    expect(page.get_by_label("On-screen text")).to_have_count(1)
    expect(page.get_by_label("On-screen text")).to_have_value("")
    history.select_option(run)
    expect(page.get_by_label("On-screen text").first).to_have_value("New opening")
    page.get_by_role("link", name="Edit timeline").click()
    page.wait_for_url("**/#editor/**")
    page.get_by_role("link", name="Generate video", exact=True).wait_for()
    # Use an imported product image and an existing take in a second board.
    page.goto(str(api.base_url) + "#generate/new/product")
    image = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc=size=320x180",
            "-frames:v",
            "1",
            "-threads",
            "1",
            "-c:v",
            "png",
            "-f",
            "image2pipe",
            "-",
        ]
    )
    page.get_by_role("combobox", name="Project", exact=True).select_option(
        label="Short film"
    )
    page.get_by_label("Generation history").wait_for()
    page.get_by_label("Import Scene source").set_input_files(
        {"name": "product.png", "mimeType": "image/png", "buffer": image}
    )
    expect(page.get_by_alt_text("Scene source")).to_be_visible()
    page.get_by_label("On-screen text").fill("Try it today")
    page.get_by_label("Seconds", exact=True).fill("1")
    button("Add scene").click()
    page.get_by_label("Generation method").last.select_option("manual")
    page.get_by_label("Production notes").fill("Reuse first take")
    page.get_by_role("combobox", name="Finished take", exact=True).select_option(
        index=1
    )
    page.get_by_role("button", name=re.compile("^Generate storyboard")).click()
    button("Append storyboard").wait_for(timeout=90000)
    second.evaluate("v => v.play()")
    assert second.evaluate("v => v.duration") == 1
    assert not errors, errors
    print(
        "Product ad, manual take, studio playback, generation, regeneration, replacement, export, history and editor route passed."
    )


if __name__ == "__main__":
    with (
        TemporaryDirectory() as directory,
        instance(Path(directory)) as (api, _),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome"),
            args=["--disable-gpu", "--num-raster-threads=1"],
        )
        try:
            page = browser.new_page(viewport={"width": 1100, "height": 760})
            verify(page, api)
        except Exception:
            print(page.locator("body").inner_text()[-1500:])
            raise
        finally:
            browser.close()
