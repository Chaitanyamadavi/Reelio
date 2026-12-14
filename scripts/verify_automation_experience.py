"""Exercise the authenticated Reelio browser workflow with synthetic footage."""

import argparse
import json
import subprocess
from pathlib import Path

from playwright.sync_api import expect, sync_playwright


def verify(origin, chrome, output, footage=None, footage_start=105):
    output.mkdir(parents=True, exist_ok=True)
    fixture = output / "Light-study source.mp4"
    reference = output / "Lighting reference.mp4"
    if footage:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-ss",
                str(footage_start),
                "-i",
                str(footage),
                "-f",
                "lavfi",
                "-i",
                "sine=f=440:d=4",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-t",
                "4",
                "-vf",
                "scale=640:-2,fps=30",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                str(fixture),
            ],
            check=True,
        )
    else:
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=640x360:r=30:d=4",
                "-f",
                "lavfi",
                "-i",
                "sine=f=440:d=4",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(fixture),
            ],
            check=True,
        )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-i",
            str(fixture),
            "-vf",
            "hue=h=45:s=0.75",
            "-t",
            "2",
            "-an",
            str(reference),
        ],
        check=True,
    )
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=chrome, headless=True, args=["--disable-dev-shm-usage"]
        )
        page = browser.new_page(
            viewport={"width": 1440, "height": 1024}, device_scale_factor=1
        )
        page.goto(origin)
        expect(
            page.get_by_role(
                "heading", name="Your footage. Your vision. AI does the editing."
            )
        ).to_be_visible()
        assert (
            page.get_by_role("button", name="Use this style:", exact=False).count() == 6
        )
        page.screenshot(path=output / "desktop-home.png")
        page.locator("#skills").evaluate(
            "(section) => section.scrollIntoView({block: 'start', behavior: 'instant'})"
        )
        page.screenshot(path=output / "desktop-skills.png")
        page.get_by_role("button", name="Play Clean Cut example").click()
        expect(page.get_by_label("Clean Cut rendered example")).to_be_visible()
        page.get_by_role("button", name="Use this style: Cinematic Intro").click()
        dialog = page.get_by_role("dialog")
        expect(dialog.get_by_text("Signed in", exact=True)).to_be_visible(
            timeout=15_000
        )
        dialog.get_by_label("Describe your edit").fill(
            "Use only the first two seconds. Create a cinematic landscape opening titled First Light. Keep the source audio and use a sunset accent inspired by the reference."
        )
        dialog.get_by_label("Source footage").set_input_files(str(fixture))
        dialog.get_by_label("Reference video").set_input_files(str(reference))
        dialog.get_by_role("checkbox").check()
        dialog.get_by_role("button", name="Start editing").click()
        expect(page.get_by_role("heading", name="AI Director")).to_be_visible(
            timeout=30_000
        )
        project = page.url.rsplit("/", 1)[1]
        project_api = origin + f"/api/projects/{project}"
        denied = page.request.post(
            project_api + "/automation",
            data={
                "provider": "codex",
                "instruction": "Unauthorized",
                "authorized": True,
            },
        )
        assert denied.status == 422
        expect(
            page.get_by_role("button", name="Approve edit", exact=True)
        ).to_be_visible(timeout=180_000)
        assert page.request.get(project_api + "/snapshot").json()["revision"] == 0
        review = page.get_by_role("region", name="Proposed edit")
        expect(review).to_contain_text("First Light")
        review.locator("summary").click()
        expect(review.get_by_text(fixture.name).first).to_be_visible()
        page.screenshot(path=output / "proposed-cuts.png")
        page.get_by_role("button", name="Approve edit", exact=True).click()
        expect(
            page.get_by_role("button", name="Approve and export", exact=True)
        ).to_be_visible(timeout=100_000)
        expect(page.get_by_label("Edited preview video")).to_be_visible()
        page.wait_for_function(
            "() => document.querySelector('video[aria-label=\"Edited preview video\"]').readyState >= 2"
        )
        page.screenshot(path=output / "desktop-editor.png")
        page.get_by_label("Request a change").fill(
            "Keep the same two-second selection and cinematic style. Replace the opening title with Gold Horizon and make the accent a brighter gold."
        )
        page.get_by_label("Style", exact=True).select_option("cinematic-intro")
        page.get_by_role("checkbox").check()
        page.get_by_role("button", name="Send refinement").click()
        expect(
            page.get_by_role("button", name="Approve edit", exact=True)
        ).to_be_visible(timeout=180_000)
        expect(review).to_contain_text("Gold Horizon")
        page.get_by_role("button", name="Approve edit", exact=True).click()
        expect(
            page.get_by_role("button", name="Approve and export", exact=True)
        ).to_be_visible(timeout=100_000)
        page.get_by_role("button", name="Approve and export", exact=True).click()
        download = page.get_by_role("link", name="Download finished video")
        expect(download).to_be_visible(timeout=100_000)
        href = download.get_attribute("href")
        exported = output / "authenticated-edit.mp4"
        exported.write_bytes(page.request.get(origin + href).body())
        probe = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames:format=duration",
                    "-of",
                    "json",
                    str(exported),
                ],
                text=True,
            )
        )
        snapshot = page.request.get(project_api + "/snapshot").json()
        assert snapshot["revision"] == 2, snapshot["revision"]
        assert any(
            "Gold Horizon" in text["text"]
            for text in snapshot["project"]["timeline"]["text"]
        )

        mobile = browser.new_page(
            viewport={"width": 390, "height": 844},
            is_mobile=True,
            has_touch=True,
            device_scale_factor=1,
        )
        mobile.goto(origin)
        expect(mobile.get_by_role("button", name="Start an edit")).to_be_visible()
        mobile.screenshot(path=output / "mobile-home.png")
        mobile.goto(f"{origin}/#editor/{project}")
        expect(
            mobile.get_by_role("link", name="Download finished video")
        ).to_be_visible(timeout=15_000)
        assert mobile.evaluate(
            "() => document.documentElement.scrollWidth <= window.innerWidth"
        )
        mobile.wait_for_function(
            "() => document.querySelector('video[aria-label=\"Edited preview video\"]').readyState >= 2"
        )
        mobile.screenshot(path=output / "mobile-editor.png")
        page.get_by_label("Request a change").fill(
            "Try a brighter version of the opening title."
        )
        page.get_by_role("button", name="Send refinement").click()
        expect(
            page.get_by_text("Your agent is planning the edit…", exact=True)
        ).to_be_visible(timeout=30_000)
        page.get_by_role("button", name="Cancel current edit").click()
        expect(page.get_by_text("Edit cancelled.", exact=True)).to_be_visible(
            timeout=15_000
        )
        assert page.request.get(project_api + "/snapshot").json()["revision"] == 2
        browser.close()
    evidence = {
        "project": project,
        "agent": "authenticated Codex",
        "revision": snapshot["revision"],
        "cancelled_refinement_preserved_revision": True,
        "export": probe,
    }
    (output / "verification.json").write_text(
        json.dumps(evidence, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(evidence, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("origin")
    parser.add_argument("chrome")
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--footage", type=Path, help="Optional original or authorized moving footage."
    )
    parser.add_argument("--footage-start", type=float, default=105)
    args = parser.parse_args()
    verify(args.origin, args.chrome, args.output, args.footage, args.footage_start)
