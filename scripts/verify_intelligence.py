"""Exercise visual-first discovery and range transcription on generated media."""

import argparse
import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_workflow import inspector, instance


def fixture(path):
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=red:s=384x216:r=24:d=4[a];color=blue:s=384x216:r=24:d=6,drawtext=text='MATCH POINT':fontsize=42:fontcolor=white:x=(w-tw)/2:y=(h-th)/2[b];testsrc2=s=384x216:r=24:d=4[c];[a][b][c]concat=n=3:v=1:a=0",
            "-f",
            "lavfi",
            "-i",
            "flite=text='The blue team wins the game. What a wonderful surprise.':voice=slt,adelay=4500,apad=whole_dur=14",
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-t",
            "14",
            path,
        ],
        check=True,
    )


def verify(folder, args):
    video = args.output / "fixture.mp4"
    fixture(video)
    with instance(folder) as (api, _), sync_playwright() as playwright:
        project = (
            api.post("/api/projects", json={"name": "Discovery"})
            .raise_for_status()
            .json()["id"]
        )
        root = f"/api/projects/{project}"
        asset = (
            api.post(
                root + "/assets?filename=fixture.mp4",
                content=video.read_bytes(),
                headers={"content-type": "application/octet-stream"},
            )
            .raise_for_status()
            .json()["id"]
        )
        browser = playwright.chromium.launch(executable_path=args.chrome, headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        dialog = inspector(page, api, project)
        dialog.get_by_text("Media intelligence", exact=True).click()
        dialog.get_by_label("Analysis profile").select_option("sports")
        if args.deep:
            dialog.get_by_label("Deep visual search", exact=False).check()

        def launch(button, approval=None):
            with page.expect_response(
                lambda r: r.url.endswith("/workflows/media")
            ) as submitted:
                dialog.get_by_role("button", name=button, exact=True).click()
            path = root + "/workflows/" + submitted.value.json()["id"]
            if approval:
                dialog.get_by_role("button", name=approval, exact=True).click()
            try:
                expect(
                    dialog.get_by_text("2 of 2 complete · succeeded", exact=True)
                ).to_be_visible(timeout=60000)
            except Exception:
                print(dialog.inner_text()[-2000:], errors)
                raise
            return api.get(path).raise_for_status().json()["tasks"]["analysis"]

        index = launch("Index video", "Approve media index" if args.deep else None)
        assert index["artifact"]["highlights"]
        assert all(not h["dialogue"] for h in index["artifact"]["highlights"])
        expect(dialog.get_by_text("Ranked highlights")).to_be_visible()

        def query(text):
            dialog.get_by_label("Search indexed media").fill(text)
            with page.expect_response(
                lambda r: r.url.endswith("/media/search")
            ) as response:
                dialog.get_by_role("button", name="Search or rank highlights").click()
            return response.value.json()["matches"][0]

        visual = query("find a quiet red scene")
        assert visual["evidence"]["start_us"] < 4000000
        ocr = query("MATCH POINT")
        assert "MATCH POINT" in ocr["evidence"]["text"], ocr
        dialog.get_by_role("button", name="Preview match").first.click()
        expect(dialog.get_by_label("Indexed video preview")).to_be_visible()
        dialog.get_by_text("Transcribe a selected range").first.click()
        dialog.get_by_label("Start (s)").first.fill("4")
        dialog.get_by_label("End (s)").first.fill("10")
        speech = launch("Review clip transcription", "Approve clip transcription")
        assert (
            speech["artifact"]["start_us"] == 4000000
            and speech["artifact"]["end_us"] == 10000000
        )
        cues = speech["artifact"]["segments"]
        assert cues and all(
            4000000 <= c["start_us"] < c["end_us"] <= 10000000 for c in cues
        )
        spoken = query("wonderful surprise")
        assert "wonderful" in spoken["dialogue"].lower(), spoken
        words = [
            w for c in cues for w in c["words"] if "wonderful" in w["text"].lower()
        ]
        assert words and spoken["match_us"] == words[0]["start_us"], spoken
        assert api.get(root + "/snapshot").json()["revision"] == 0
        assert not errors, errors
        browser.close()
    with instance(folder) as (api, _):
        url = root + "/workflows/media/search"
        result = (
            api.post(url, json={"asset_id": asset, "query": "wonderful surprise"})
            .raise_for_status()
            .json()
        )
        assert result["matches"][0] == spoken
    report = {
        "index": index,
        "visual": visual,
        "ocr": ocr,
        "speech": speech,
        "spoken": spoken,
        "restarted": True,
    }
    (args.output / "results.json").write_text(json.dumps(report, indent=2) + "\n")
    print(
        "Passed",
        index["artifact"]["frames"],
        "frames",
        index["artifact"]["scenes"],
        "scenes",
        ocr["evidence"]["text"],
        [c["text"] for c in cues],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--chrome", default=shutil.which("google-chrome") or shutil.which("chromium")
    )
    parser.add_argument("--deep", action="store_true")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(exist_ok=False, parents=True)
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), args)
