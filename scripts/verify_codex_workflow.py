"""Exercise an installed, signed-in Codex CLI using only the verified public-media fixture."""

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

import httpx
from reelio_clipping.demo import ROOT, local_api

TOOLS = (
    "check_reelio_connection",
    "list_projects",
    "create_director_session",
    "get_director_session",
    "get_project_context",
    "get_reference_analysis",
    "create_editing_plan",
    "dry_run_editing_plan",
    "execute_editing_plan",
    "get_plan_status",
    "get_quality_report",
    "revise_editing_plan",
    "finalize_director_session",
)


def verify(output: Path, codex: str):
    fixture = json.loads((output / "production.json").read_text())["agent_fixture"]
    project = fixture["project_id"]
    calls = []

    with (
        local_api(output / "projects") as api,
        TemporaryDirectory(prefix="reelio-agent-fixture-") as work,
    ):
        client = httpx.Client(base_url=api, trust_env=False, timeout=20)
        directory = output / "codex"
        directory.mkdir(exist_ok=True)
        cfg = {
            "command": sys.executable,
            "args": ["-m", "reelio_mcp", "--api-url", api, "--project-id", project],
            "cwd": str(ROOT / "backend"),
            "enabled_tools": list(TOOLS),
            "default_tools_approval_mode": "approve",
        }
        command = [
            codex,
            "-a",
            "never",
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--skip-git-repo-check",
            "--sandbox",
            "read-only",
            "-C",
            work,
            "--json",
        ]
        for name, value in cfg.items():
            command.extend(("-c", f"mcp_servers.reelio.{name}={json.dumps(value)}"))

        def cli(name, prompt):
            path = directory / f"{name}.jsonl"
            with (
                path.open("w") as log,
                (directory / f"{name}.stderr").open("w") as errors,
            ):
                subprocess.run(
                    [*command, prompt],
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=errors,
                    timeout=180,
                    check=True,
                )
            for line in path.read_text().splitlines():
                event = json.loads(line)
                item = event.get("item", {})
                if (
                    event.get("type") == "item.completed"
                    and item.get("type") == "mcp_tool_call"
                ):
                    calls.append(
                        {
                            "tool": item.get("tool"),
                            "arguments_bytes": len(
                                json.dumps(item.get("arguments", {})).encode()
                            ),
                            "result_bytes": len(
                                json.dumps(item.get("result", {})).encode()
                            ),
                        }
                    )

        def request(method, route, **kwargs):
            result = client.request(method, route, **kwargs)
            result.raise_for_status()
            return result.json()

        sessions = f"/api/projects/{project}/director/sessions"
        before = {entry["id"] for entry in request("GET", sessions)}
        prefix = (
            "This is a user-authorized Reelio integration test using public NASA moving imagery and public-domain LibriVox narration. "
            "Use only Reelio MCP, no shell or other tools. Do not send or request images or transcript text. "
            f"The project UUID is {project}. "
        )
        cli(
            "01-plan",
            prefix
            + (
                "Discover the scoped project. Create a Director session and a 66-second landscape creative brief for the existing "
                f'documentary timeline. Set objective "A story told above Earth — external agent review", duration_us 66000000, '
                f'sources {json.dumps(fixture["assets"])}, references ["{fixture["reference"]}"], format 16:9 at 1920x1080 and 30 fps. '
                "Read compact project context. Create and dry-run a reference-guided plan for a preview with one edit stage; "
                f"use saved profile ID {fixture['profile']}, with preview true, export false, approvals true and mode eco. "
                "Execute it, then stop at the approval checkpoint. Report the session and plan IDs."
            ),
        )
        candidates = [
            item for item in request("GET", sessions) if item["id"] not in before
        ]
        assert len(candidates) == 1, candidates
        session = candidates[0]["id"]
        root = f"{sessions}/{session}"

        def wait_with_approvals():
            deadline = monotonic() + 420
            approved = []
            while monotonic() < deadline:
                status = request("GET", f"{root}/status")
                if status["status"] == "approval":
                    assert (
                        request(
                            "POST",
                            f"{root}/resume",
                            json={"plan_id": status["plan_id"]},
                        )["status"]
                        == "approval"
                    )
                    stage = next(
                        item
                        for item in status["receipts"]
                        if item["status"] != "succeeded"
                    )
                    grant = f"{root}/stages/{stage['stage_id']}"
                    # The test operator authorizes a specific checkpoint for this
                    # public fixture. The MCP process cannot mint the grant.
                    denied = client.post(
                        f"{grant}/grant",
                        headers={
                            "X-Reelio-Client": "mcp",
                            "X-Reelio-Director-Consent": "user-approved",
                        },
                    )
                    assert denied.status_code == 422
                    response = request(
                        "POST",
                        f"{grant}/grant",
                        headers={
                            "Origin": api,
                            "Sec-Fetch-Site": "same-origin",
                            "X-Reelio-Director-Consent": "user-approved",
                        },
                    )
                    request("POST", f"{grant}/approve", json=response)
                    request(
                        "POST", f"{root}/resume", json={"plan_id": status["plan_id"]}
                    )
                    approved.append(stage["stage_id"])
                elif status["status"] == "succeeded":
                    return status, approved
                elif status["status"] not in {"queued", "running"}:
                    raise RuntimeError(str(status)[:2000])
                sleep(0.5)
            raise TimeoutError(
                "The agent production workflow did not reach its next checkpoint."
            )

        first, first_approvals = wait_with_approvals()
        preview = first["renders"][-1]["id"]
        cli(
            "02-revise",
            prefix
            + (
                f"Continue Director session {session}. Its inspected preview is {preview}. Read its quality report and project context. "
                'The verified fixture operator asks to make captions smaller. Use revise_editing_plan with structured feedback category "captions", '
                f'preview_id "{preview}" and the current session and timeline revisions. Reuse the existing brief. '
                'Create one edit stage with {"kind":"refinement","caption_size":34}, then a preview, then a final export, keeping Eco mode. '
                "Include approval checkpoints before the edit and the export. Dry-run, execute and stop at the next checkpoint."
            ),
        )
        final, final_approvals = wait_with_approvals()
        assert len(final_approvals) == 2 and final["version"] == 2, final
        output_record = final["renders"][-1]
        final_id = output_record["id"]
        cli(
            "03-finalize",
            prefix
            + (
                f"Inspect the quality report for final render {final_id} in session {session}. Verify its stream settings "
                "and timeline duration, then finalize the completed session using its current session revision. Report technical findings."
            ),
        )
        finalized = request("GET", f"{root}/status")
        assert finalized["status"] == "finalized", finalized
        report = output_record["report"]
        assert (
            report["resolution"] == {"width": 1920, "height": 1080}
            and report["frames"] == 1980
        )
        video = client.get(f"{root}/renders/{final_id}/content", timeout=30)
        video.raise_for_status()
        (directory / "codex-final.mp4").write_bytes(video.content)
        (directory / "verification.json").write_text(
            json.dumps(
                {
                    "status": finalized["status"],
                    "session": session,
                    "approvals": first_approvals + final_approvals,
                    "tool_calls": calls,
                    "report": report,
                },
                indent=2,
            )
            + "\n"
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("verified_fixture", type=Path)
    parser.add_argument("--codex", default=shutil.which("codex"))
    args = parser.parse_args()
    if not args.codex:
        parser.error("Install and sign in to the Codex CLI before running this test.")
    verify(args.verified_fixture.resolve(), args.codex)


if __name__ == "__main__":
    main()
