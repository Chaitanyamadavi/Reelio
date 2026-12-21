"""Browser regression for an isolated, running development instance. No provider calls."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright


def fixture(root):
    events = [12, 41, 70, 99, 128, 157, 186, 215, 244, 296]
    enable = "+".join(f"between(t,{x - 4},{x + 4})" for x in events)
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=0x183948:s=480x270:r=15:d=300",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=480x270:r=15:d=300",
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=.8*(random(0)-.5)*between(t\,260\,277):s=16000:d=300",
            "-filter_complex",
            f"[0][1]overlay=enable='{enable}'",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            str(root / "ten.mp4"),
        ],
        check=True,
    )
    data = []
    for t in events[:-1]:
        anchor = t * 1000000 - 1250000
        words = [
            {"text": v, "start_us": anchor + delta, "end_us": anchor + delta + 500000}
            for v, delta in [("Never", -600000), ("SURRENDER", 0)]
        ]
        data.append(
            {
                "text": "Never SURRENDER",
                "start_us": words[0]["start_us"],
                "end_us": words[-1]["end_us"],
                "words": words,
            }
        )
    (root / "cues.json").write_text(json.dumps(data))


def verify(page, root):
    def button(s):
        return page.get_by_role("button", name=s, exact=True)

    def click(s):
        button(s).click()

    expect(page.locator(".category-grid button")).to_have_count(4)
    click("Anime Shorts")
    page.get_by_label("Local video").set_input_files(root / "ten.mp4")
    expect(page.locator(".source-info")).to_contain_text("5:00")
    click("Pick for me")
    expect(page.locator(".template-grid [aria-pressed=true]")).to_have_count(1)
    click("Anime Kinetic")
    page.locator('input[accept*="srt"]').set_input_files(root / "cues.json")
    page.get_by_label("Target Shorts").select_option("10")
    click("Generate Shorts")
    expect(button("Short 10")).to_be_visible(timeout=110000)
    ranges = page.locator(
        ".short-list button[aria-pressed] span small:first-child"
    ).all_text_contents()
    assert len(set(ranges)) == 10 and any("00:05:00" in value for value in ranges)

    def timeline():
        url = page.get_by_role("link", name="Open in Editor").get_attribute("href")
        return page.request.get(
            page.url.split("#")[0]
            + "api/projects/"
            + url.split("/")[1]
            + "/timeline/state"
        ).json()

    before = timeline()
    page.locator(".short-toolbar").get_by_text("Edit with Agent").click()
    page.get_by_label("Editing instructions").fill(
        "make the captions bold cyan, highlight SURRENDER in green, and punch in on the reaction."
    )
    click("Propose edit")
    expect(button("Apply edit")).to_be_enabled(timeout=90000)
    assert before == timeline()
    page.get_by_label("Proposal preview").evaluate("v=>v.play()")
    click("Apply edit")
    expect(button("Undo edit")).to_be_visible()
    after = timeline()["timeline"]
    style = after["text"][0]["style"]
    assert style["colour"] == "#00FFFF" and style["accents"][0]["animation"] == "pop"
    assert before["timeline"]["camera"] != after["camera"]
    page.wait_for_function(
        "()=>document.querySelectorAll('.short-player video').length===2",
        timeout=100000,
    )
    page.get_by_label("Seek short").fill("6.5")
    page.wait_for_function(
        "()=>[...document.querySelectorAll('.short-player video')].every(v=>Math.abs(v.currentTime-6.5)<.05)"
    )
    assert (
        page.locator(".short-player video").evaluate_all(
            "vs=>vs.filter(v=>!v.muted).length"
        )
        == 1
    )
    click("Play")
    click("Fullscreen horizontal")
    page.wait_for_function(
        "()=>[...document.querySelectorAll('.short-player video')].every(v=>v.currentTime>6.7&&!v.paused)"
    )
    click("Exit fullscreen")
    click("Pause")
    click("Undo edit")
    expect(button("Undo edit")).to_have_count(0)
    assert timeline()["timeline"] == before["timeline"]
    print("Verified ten drafts, proposal isolation, playback and undo.")


def create(page):
    def click(name):
        page.get_by_role("button", name=name, exact=True).click()

    click("Create Video")
    page.get_by_label("Creative brief").fill(
        "Make a 6-second, 2-scene video about sunrise"
    )
    click("Plan storyboard")
    expect(page.locator(".story-shot")).to_have_count(2)
    for tool in page.get_by_label("Tool", exact=True).all():
        tool.select_option("FFmpeg")
    click("Assemble & preview")
    video = page.locator(".story-output video")
    expect(video).to_be_visible(timeout=60000)
    page.get_by_label("On-screen text").first.fill("A quiet horizon")
    page.locator(".story-shot").first.get_by_text("Animate shot").click()
    expect(page.get_by_text("Scene 1 preview")).to_be_visible(timeout=60000)
    click("Export MP4")
    expect(page.get_by_role("link", name="Download MP4")).to_be_visible(timeout=90000)
    page.wait_for_function(
        "()=>document.querySelector('.story-output video')?.duration===6"
    )
    print("Verified text-only creation, scene revision and six-second export.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url", help="Local app URL with an isolated projects directory")
    args = parser.parse_args()
    with TemporaryDirectory() as directory, sync_playwright() as pw:
        root = Path(directory)
        fixture(root)
        browser = pw.chromium.launch(channel="chrome", headless=True)
        page = browser.new_page(viewport={"width": 1350, "height": 900})
        page.goto(args.url)
        verify(page, root)
        page.goto(args.url)
        create(page)
        browser.close()
