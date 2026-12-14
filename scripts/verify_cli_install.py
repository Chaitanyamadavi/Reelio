"""Exercise an isolated Reelio npm install using its installed Playwright and MCP SDK."""

import argparse
import asyncio
import json
import os
import re
import subprocess
from pathlib import Path
from time import monotonic

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from playwright.sync_api import expect, sync_playwright


async def check_mcp(command: str, args: list[str], project: str) -> dict:
    async with (
        stdio_client(StdioServerParameters(command=command, args=args)) as (
            read,
            write,
        ),
        ClientSession(read, write) as session,
    ):
        await session.initialize()
        tools = {tool.name for tool in (await session.list_tools()).tools}
        assert {"check_reelio_connection", "get_project_context"} <= tools
        assert not {"import_media", "edit_timeline", "start_export"} & tools
        health = await session.call_tool("check_reelio_connection", {})
        assert not health.isError and "ok" in str(health)
        listed = await session.call_tool("list_projects", {})
        assert not listed.isError and project in str(listed)
        result = await session.call_tool(
            "create_director_session",
            {
                "project_id": project,
                "brief": {"objective": "Verify installed local editing runtime"},
            },
        )
        assert not result.isError, result
        identifier = result.structuredContent["id"]
        context = await session.call_tool(
            "get_project_context", {"project_id": project, "session_id": identifier}
        )
        assert not context.isError, context
        denied = await session.call_tool(
            "get_project_context",
            {
                "project_id": "00000000-0000-4000-8000-000000000000",
                "session_id": identifier,
            },
        )
        assert denied.isError and "scope" in str(denied).lower()
        return {"tools": len(tools), "check": "ok", "outside_scope": "denied"}


def verify(url: str, chrome: str, output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    source = output / "Synthetic média.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=320x180:rate=30:duration=2",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:sample_rate=48000:duration=2",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
    )

    with httpx.Client(base_url=url, trust_env=False) as client:
        assert client.get("/", headers={"Host": "public.invalid"}).status_code == 400
        assert (
            client.get(
                "/api/health", headers={"Origin": "https://foreign.invalid"}
            ).status_code
            == 403
        )
        assert client.get("/.env").status_code == 404

    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=chrome,
            headless=True,
            args=["--disable-background-networking"],
        )
        page = browser.new_page()
        page.goto(url + "/#editor")
        expect(page.get_by_role("status", name="")).to_contain_text("Connected")
        page.get_by_text("Start with an empty canvas", exact=True).click()
        page.get_by_label("Project name").fill("Packaged install fixture")
        page.get_by_role("button", name="Create project").click()
        expect(
            page.get_by_role("heading", name="Packaged install fixture")
        ).to_be_visible()
        project = page.get_by_label("Open project").input_value()
        page.get_by_label("Media file", exact=True).set_input_files(str(source))
        manual = page.get_by_text("Add clips manually", exact=True)
        if manual.is_visible():
            manual.click()
        page.get_by_label("Media to add").select_option(label=source.name)
        page.get_by_role("button", name="Add to timeline").click()
        expect(
            page.get_by_role("button", name=re.compile("at 0 seconds"))
        ).to_be_visible()
        workspace = page.locator("details.workspace-menu > summary")
        if workspace.is_visible():
            workspace.click()
        page.get_by_role("button", name="Export", exact=True).click()
        if page.locator("details.workspace-menu[open]").is_visible():
            workspace.click()
        results = {}
        for label, link in (
            ("Render preview", "reelio-preview.mp4"),
            ("Export MP4", "reelio-export.mp4"),
        ):
            start = monotonic()
            page.get_by_role("button", name=label, exact=True).click()
            output_link = page.locator(f'a[download="{link}"]')
            expect(output_link).to_be_visible(timeout=60_000)
            href = output_link.get_attribute("href")
            target = output / (
                "preview.mp4" if label == "Render preview" else "export.mp4"
            )
            response = page.request.get(url + href)
            assert response.ok
            target.write_bytes(response.body())
            probe = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=codec_type,codec_name,width,height,avg_frame_rate,nb_frames:format=duration",
                    "-of",
                    "json",
                    str(target),
                ],
                text=True,
            )
            verified = json.loads(probe)
            video, audio = verified["streams"]
            assert video["codec_name"] == "h264"
            if target.stem == "export":
                assert (video["width"], video["height"]) == (1920, 1080)
            else:
                assert (video["width"], video["height"]) == (640, 360)
            assert video["avg_frame_rate"] == "30/1" and int(video["nb_frames"]) == 60
            assert (
                audio["codec_name"] == "aac"
                and float(verified["format"]["duration"]) == 2
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-xerror",
                    "-i",
                    str(target),
                    "-f",
                    "null",
                    "-",
                ],
                check=True,
            )
            results[target.stem] = {
                "probe": verified,
                "decoded": True,
                "seconds": round(monotonic() - start, 2),
            }
        page.screenshot(path=output / "editor.png")
        browser.close()

    with httpx.Client(base_url=url, trust_env=False) as client:
        project_url = f"/api/projects/{project}"
        state = client.get(project_url + "/snapshot").raise_for_status().json()
        media_id = state["project"]["assets"][0]["id"]
        partial = client.get(
            project_url + f"/assets/{media_id}/content", headers={"Range": "bytes=0-63"}
        )
        assert (
            partial.status_code == 206 and partial.content == source.read_bytes()[:64]
        )
        assert client.get(project_url + "/integrity").json()["valid"]
    return {"project": project, "revision": state["revision"], "media": results}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("url")
    parser.add_argument("chrome")
    parser.add_argument("output", type=Path)
    parser.add_argument("--bridge", type=Path, required=True)
    parser.add_argument("--node", required=True)
    args = parser.parse_args()
    results = verify(args.url, args.chrome, args.output)
    results["mcp"] = asyncio.run(
        check_mcp(
            args.node,
            [
                os.fspath(args.bridge),
                "--project-id",
                results["project"],
                "--director-only",
            ],
            results["project"],
        )
    )
    (args.output / "smoke.json").write_text(
        json.dumps(results, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
