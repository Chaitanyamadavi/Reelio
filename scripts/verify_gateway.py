"""Compare identical workflow JSON in disposable projects. Remote use is opt-in."""

import argparse
import json
import shutil
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
from uuid import uuid4

from playwright.sync_api import expect, sync_playwright
from verify_workflow import inspector, instance

SOURCE = (
    "A cyclist leaves the harbor at dawn. The cyclist climbs a quiet road above the harbor. "
    "The road ends at a lighthouse overlooking the sea."
)


def workflow(capability="summary", **params):
    return {
        "name": "Provider check",
        "request_id": str(uuid4()),
        "revision": 0,
        "tasks": [
            {
                "id": "sample",
                "action": {"kind": "model", "capability": capability, **params},
            }
        ],
    }


def submit(api, project, body):
    root = f"/api/projects/{project}/workflows"
    run = api.post(root, json=body).raise_for_status().json()
    return root + "/" + run["id"]


def result(api, path):
    deadline = monotonic() + 210
    while monotonic() < deadline:
        run = api.get(path).raise_for_status().json()
        if run["status"] == "succeeded":
            return run
        if run["status"] in ("failed", "cancelled"):
            raise RuntimeError((run["tasks"], api.get("/api/models/usage").json()))
        sleep(0.2)
    raise TimeoutError("The provider did not finish")


def verify(folder, args):
    body = workflow(prompt=SOURCE)
    report = {"workflow": body, "runs": []}
    with instance(folder) as (api, _), sync_playwright() as playwright:
        browser = playwright.chromium.launch(executable_path=args.chrome, headless=True)
        page = browser.new_page()
        errors = []
        page.on("pageerror", lambda err: errors.append(str(err)))
        page.set_default_timeout(15000)
        canonical = None
        for provider in ["numpy"] + ([args.remote] if args.remote else []):
            project = (
                api.post("/api/projects", json={"name": "Gateway fixture"})
                .raise_for_status()
                .json()["id"]
            )
            path = submit(api, project, body)
            page.goto("about:blank")
            dialog = inspector(page, api, project)
            button = dialog.get_by_role("button", name="Approve model request")
            if provider != "numpy":
                dialog.get_by_text("Models and usage", exact=True).click()
                row = dialog.locator("summary").filter(has_text=f". {provider} ·")
                row.click()
                details = row.locator("..")
                details.get_by_role("checkbox", name="Enabled").check()
                details.get_by_role("button", name="Prefer first").click()
                dialog.get_by_role("button", name="Save model settings").click()
                expect(
                    dialog.get_by_text("External transmission requested")
                ).to_be_visible()
                expect(button).to_be_disabled()
                dialog.get_by_label("I authorize sending", exact=False).check()
            else:
                expect(
                    dialog.get_by_text("Local processing", exact=True)
                ).to_be_visible()
            button.click()
            run = result(api, path)
            expect(dialog.get_by_text("1 of 1 complete", exact=False)).to_be_visible()
            artifact = run["tasks"]["sample"]["artifact"]
            assert artifact["provider"] == provider and set(artifact["output"]) == {
                "title",
                "summary",
            }
            canonical = canonical or run["workflow"]
            assert canonical == run["workflow"]
            report["runs"].append(artifact)
            print(provider, artifact["output"], flush=True)
        if args.speech:
            wav = b""
            for cap, params in [("speech", {"prompt": SOURCE}), ("transcription", {})]:
                if cap == "transcription":
                    params["asset_id"] = (
                        api.post(
                            f"/api/projects/{project}/assets?filename=voice.wav",
                            headers={"content-type": "application/octet-stream"},
                            content=wav,
                        )
                        .raise_for_status()
                        .json()["id"]
                    )
                path = submit(api, project, workflow(cap, **params))
                page.goto("about:blank")
                dialog = inspector(page, api, project)
                expect(
                    dialog.get_by_text("Local processing", exact=True)
                ).to_be_visible()
                dialog.get_by_role("button", name="Approve model request").click()
                artifact = result(api, path)["tasks"]["sample"]["artifact"]
                if cap == "speech":
                    wav = (
                        api.get(path + "/tasks/sample/generated")
                        .raise_for_status()
                        .content
                    )
                    assert wav[:4] == b"RIFF"
                report[cap] = artifact
        report["usage"] = api.get("/api/models/usage").raise_for_status().json()
        assert not errors, errors
        browser.close()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with args.output.open("x") as stream:
        json.dump(report, stream, indent=2)
    print("Passed", args.output)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--chrome", default=shutil.which("google-chrome") or shutil.which("chromium")
    )
    parser.add_argument(
        "--remote",
        choices=["codex", "claude"],
        help="Explicitly send only the synthetic cyclist text to this signed-in client",
    )
    parser.add_argument(
        "--speech",
        action="store_true",
        help="Also exercise Flite and a previously cached local Whisper tiny",
    )
    args = parser.parse_args()
    if args.output.exists():
        parser.error("Choose a fresh report path.")
    with TemporaryDirectory() as tmp:
        verify(Path(tmp), args)
