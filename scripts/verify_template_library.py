"""Real browser reference to template to export check. Run after npm run build."""

import json
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from playwright.sync_api import expect, sync_playwright
from verify_automation_templates import media_check, recording
from verify_workflow import ROOT, instance


def check(page, api, folder):
    def button(name):
        return page.get_by_role("button", name=name, exact=True)

    def select(name):
        return page.get_by_role("combobox", name=name, exact=True)

    def ready(name):
        video = page.get_by_label(name, exact=True)
        expect(video).to_be_visible(timeout=90000)
        page.wait_for_function(
            "v=>v.readyState>=2", arg=video.element_handle(), timeout=20000
        )
        return video

    page.goto(str(api.base_url) + "/#template-builder")
    expect(page.get_by_label("Reference video", exact=True)).to_be_in_viewport()
    button("Close builder").click()
    page.get_by_role("link", name="Build a template", exact=True).click()
    expect(page.get_by_label("Reference video", exact=True)).to_be_in_viewport()
    button("Close builder").click()
    button("Build a template").click()
    select("Style family").select_option("Anime")
    page.get_by_label("Template name", exact=True).fill("Orbit")
    assets = ROOT / "frontend/src/assets"
    page.get_by_label("Reference video", exact=True).set_input_files(
        assets / "templates/clean-captions.mp4"
    )
    button("Analyze reference").click()
    expect(page.locator(".learn-evidence strong")).to_have_count(9, timeout=45000)
    assert not api.get("/api/projects").json()
    select("Composition").select_option("blur")
    page.get_by_label("Cut spacing (ms)").fill("2000")
    button("Save template").click()
    demo = ready("Template preview")
    page.wait_for_function("v=>v.currentTime>.1", arg=demo.element_handle())
    select("Composition").select_option("fill")
    button("Save new version").click()
    expect(select("Version")).to_have_value("2", timeout=60000)
    ready("Template preview")
    select("Version").select_option("1")
    expect(select("Composition")).to_have_value("blur")
    with page.expect_download() as result:
        button("Export JSON").click()
    path = folder / "template.json"
    result.value.save_as(path)
    data = json.loads(path.read_text())
    assert data["recipe"]["background"] == "blur" and "mp4" not in path.read_text()
    page.get_by_label("Import JSON").set_input_files(path)
    expect(button("Save template")).to_be_visible()
    page.get_by_label("Template name", exact=True).fill("Orbit copy")
    button("Save template").click()
    ready("Template preview")
    expect(button("Use Orbit copy template")).to_be_visible()
    print("Reference analysis, playback, two versions and JSON round trip passed")
    page.get_by_label("New source video", exact=True).set_input_files(
        assets / "clean-cut-before.mp4"
    )
    subtitles = folder / "new.srt"
    subtitles.write_text("1\n00:00:00,400 --> 00:00:01,700\nIndependent words\n")
    page.get_by_label("Source subtitles (optional)").set_input_files(subtitles)
    button("Create video from template").click()
    ready("vertical preview")
    ready("before preview")
    child = (
        page.get_by_role("link", name="Open in Editor")
        .get_attribute("href")
        .split("/")[1]
    )
    projects = api.get("/api/projects").json()
    assert len(projects) == 2, projects
    project = api.get("/api/projects/" + child).json()
    assert [a["filename"] for a in project["assets"]] == ["clean-cut-before.mp4"]
    timeline = project["timeline"]
    assert timeline["production"]["recipe"]["origin"]["name"] == "Orbit copy"
    assert "Independent words" in str(timeline["text"])
    for axis in ("x", "y"):
        assert timeline["text"][0]["style"][axis] == data["recipe"]["caption"][axis]
    assert (
        timeline["background"]["mode"] == "blur"
        and len(timeline["tracks"][0]["clips"]) >= 3
    )
    with page.expect_download(timeout=150000) as download:
        button("Download").click()
    out = folder / "result.mp4"
    download.value.save_as(out)
    media_check(out, (720, 1280), "24/1")
    subprocess.run(
        ["ffmpeg", "-v", "error", "-xerror", "-i", out, "-f", "null", "-"], check=True
    )
    print("Independent source, automatic editable timeline and real export passed")
    with page.expect_popup() as editor:
        page.get_by_role("link", name="Open in Editor").click()
    tab = editor.value
    expect(tab.get_by_role("link", name="Build a template")).to_have_attribute(
        "target", "_blank"
    )
    tab.get_by_text("Production templates", exact=True).click()
    picker = tab.locator(".editor-templates .look-picker select")
    expect(picker.locator("option", has_text="Orbit · v2")).to_have_count(1)
    picker.select_option(label="Orbit · v2")
    with tab.expect_response(
        lambda response: (
            response.url.endswith("/clipping/template")
            and response.request.method == "PUT"
        ),
        timeout=60000,
    ) as update:
        tab.locator(".editor-templates").get_by_role(
            "button", name="Apply template", exact=True
        ).click()
    assert update.value.ok, update.value.text()
    revised = api.get("/api/projects/" + child).json()["timeline"]
    assert revised["production"]["recipe"]["origin"]["version"] == 2
    assert revised["background"]["mode"] == "fill"
    expect(tab.get_by_label("Vertical layout", exact=False).first).to_have_value(
        "fill", timeout=30000
    )
    tab.close()
    page.reload()
    button("My templates").click()
    with page.expect_file_chooser() as picker:
        button("Use Orbit template").click()
    picker.value.set_files(assets / "clean-cut-before.mp4")
    expect(select("Vertical layout")).to_have_value("fill")
    print("Editor persisted the new version and Ready-to-Go loaded it")
    page.reload()
    path, subs = recording(folder)
    button("Movie Shorts").click()
    expect(page.get_by_role("link", name="Build a template")).to_have_attribute(
        "target", "_blank"
    )
    page.get_by_label("Local video").set_input_files(path)
    select("Target Shorts").select_option("1")
    select("Maximum (s)").select_option("20")
    page.get_by_text("Add subtitles for ranking and captions").click()
    page.get_by_label("Timed transcript").set_input_files(subs)
    select("Collection").select_option(label="My templates")
    button("Orbit copy").click()
    expect(select("Vertical layout")).to_have_value("blur")
    button("Generate Shorts").click()
    ready("vertical preview")
    short = (
        page.get_by_role("link", name="Open in Editor")
        .get_attribute("href")
        .split("/")[1]
    )
    timeline = api.get("/api/projects/" + short).json()["timeline"]
    assert timeline["production"]["recipe"]["origin"]["name"] == "Orbit copy"
    assert timeline["background"]["mode"] == "blur" and timeline["text"]
    print("Generated a captioned highlight from an independent 75 s recording")


def main():
    with (
        TemporaryDirectory() as tmp,
        instance(Path(tmp)) as (api, _),
        sync_playwright() as pw,
    ):
        browser = pw.chromium.launch(
            executable_path=shutil.which("google-chrome"),
            args=["--disable-gpu", "--num-raster-threads=1"],
        )
        page = browser.new_page(viewport={"width": 1100, "height": 720})
        errors = []
        page.on("pageerror", errors.append)
        try:
            check(page, api, Path(tmp))
            assert not errors, errors
        except Exception:
            print(
                errors,
                page.locator("body").inner_text()[-2200:],
                (Path(tmp) / "api.log").read_text()[-1200:],
            )
            raise
        finally:
            browser.close()


if __name__ == "__main__":
    main()
