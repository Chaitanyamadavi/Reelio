"""Approve a guided, multi-agent production in a disposable local editor."""

import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_workflow import inspector, instance

BRIEF = 'Make a quick cinematic 4-second edit titled "Dawn Ride at the Harbor" with clear audio.'


def verify(folder, chrome, output):
    source = folder / "harbor.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=640x360:rate=30:duration=5",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=5",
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
    with instance(folder) as (api, _), sync_playwright() as playwright:
        project = (
            api.post(
                "/api/projects",
                json={
                    "name": "Director demo",
                    "settings": {"resolution": {"width": 640, "height": 360}},
                },
            )
            .raise_for_status()
            .json()["id"]
        )
        root = f"/api/projects/{project}"
        api.post(
            root + "/assets?filename=harbor.mp4&initialize_timeline=true",
            content=source.read_bytes(),
            headers={"content-type": "application/octet-stream"},
        ).raise_for_status()
        browser = playwright.chromium.launch(executable_path=chrome, headless=True)
        page = browser.new_page()
        page.set_default_timeout(30000)
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        dialog = inspector(page, api, project)
        dialog.get_by_text("New AI Director production").click()
        dialog.get_by_label("Production brief").fill(BRIEF)
        dialog.get_by_text("Models by role").click()
        dialog.get_by_label("Story and screenplay").select_option(
            "local-summary:summary"
        )
        with page.expect_response(
            lambda r: r.url.endswith("/workflows/production")
        ) as submission:
            dialog.get_by_role("button", name="Start production").click()
        run = submission.value.json()
        path = root + "/workflows/" + run["id"]
        for label in [
            "Approve model request",
            "Approve video editing",
            "Approve edit timeline",
            "Approve export mp4",
        ]:
            try:
                button = dialog.get_by_role("button", name=label)
                expect(button).to_be_visible(timeout=30000)
                if label == "Approve edit timeline":
                    expect(
                        dialog.get_by_text("Replace the current full-length clip")
                    ).to_be_visible()
                    assert api.get(root + "/snapshot").json()["revision"] == 1
                if label == "Approve export mp4":
                    expect(dialog.get_by_label("Workflow preview")).to_be_visible()
                    assert api.get(path + "/tasks/final/video").status_code == 404
                button.click()
            except Exception:
                print(dialog.inner_text()[-3000:], errors)
                raise
        link = dialog.get_by_role("link", name="Download MP4")
        expect(link).to_be_visible(timeout=30000)
        final = api.get(path).raise_for_status().json()
        tasks = final["tasks"]
        assert final["status"] == "succeeded" and all(
            t["attempts"] == 1 for t in tasks.values()
        )
        assert {key for key, task in tasks.items() if task["approved"]} == {
            "model-story",
            "editing",
            "apply",
            "final",
        }
        assert tasks["story"]["artifact"]["profile"] == "local-summary"
        publication = tasks["publishing"]["artifact"]["output"]
        assert (
            publication["title"] == "Dawn Ride at the Harbor"
            and BRIEF not in publication["description"]
        )
        report = tasks["inspection"]["artifact"]["output"]["report"]
        assert (
            publication["preview_id"] == report["id"] and report["sampled_frames"] > 0
        )
        assert not report["black_frames"] and not report["clipped_samples"]
        shots = tasks["editing"]["artifact"]["output"]["shots"]
        assert [(s["start_us"], s["end_us"]) for s in shots] == [
            (0, 2000000),
            (3000000, 5000000),
        ]
        assert len(tasks["quality"]["artifact"]["output"]["refinements"]) == 2
        snapshot = api.get(root + "/snapshot").json()
        timeline = snapshot["project"]["timeline"]
        assert snapshot["revision"] == 2 and len(timeline["tracks"][0]["clips"]) == 2
        assert timeline["text"][0]["text"] == "Dawn Ride at the Harbor"
        dest = output / "production.mp4"
        dest.write_bytes(api.get(link.get_attribute("href")).raise_for_status().content)
        assert (
            hashlib.sha256(dest.read_bytes()).hexdigest()
            == tasks["final"]["artifact"]["sha256"]
        )
        events = api.get(path + "/events").json()
        assert not errors, errors
        browser.close()
    probe = json.loads(
        subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-of",
                "json",
                "-show_entries",
                "stream=width,height,avg_frame_rate,nb_frames,codec_name,duration:format=duration",
                dest,
            ]
        )
    )
    video, audio = probe["streams"]
    assert (
        video["width"],
        video["height"],
        video["avg_frame_rate"],
        video["nb_frames"],
    ) == (640, 360, "30/1", "120")
    assert (
        video["codec_name"] == "h264"
        and audio["codec_name"] == "aac"
        and float(probe["format"]["duration"]) == 4
    )
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", dest, "-f", "null", "-"], check=True
    )
    (output / "production.json").write_text(
        json.dumps(
            {"run": final, "events": events, "probe": probe, "decoded": True}, indent=2
        )
        + "\n"
    )
    print("Passed", len(tasks), "tasks", probe)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chrome", default=shutil.which("google-chrome") or shutil.which("chromium")
    )
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False, parents=True)
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), args.chrome, args.output.resolve())
