# Connecting an external Director agent

Start Reelio with `npm run dev` and confirm the backend responds.

```sh
curl --fail http://127.0.0.1:8000/api/health
```

Use the absolute path to the checkout and set an explicit media inbox only when the agent needs to import additional media. Existing projects and imported assets remain accessible when the media inbox is omitted. The stdio bridge uses a numeric HTTP loopback origin.

## Claude Code

From the workspace where the agent will edit, register the local stdio server.

```sh
claude mcp add --scope local --transport stdio reelio -- \
  uv run --directory /absolute/path/to/Reelio/backend --locked \
  python -m reelio_mcp --api-url http://127.0.0.1:8000
claude mcp list
```

Open Claude Code in the configured workspace, enter `/mcp` and select Reelio. See the [Claude Code MCP guide](https://code.claude.com/docs/en/mcp).

## Codex

Register the same stdio command.

```sh
codex mcp add reelio -- \
  uv run --directory /absolute/path/to/Reelio/backend --locked \
  python -m reelio_mcp --api-url http://127.0.0.1:8000
codex mcp list
```

Open Codex and check `/mcp`. Approve the interactive client prompts according to your workspace policy. Clients can prompt for a tool call independently of Reelio's stage and frame approvals. See the [Codex MCP guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli).

Append `--media-root /absolute/path/to/media-inbox` to the server arguments if needed. If the agent cannot find `uv`, use its absolute executable path. Preinstall the pinned backend environment with `uv sync --directory backend --locked`. The repository's [README](../README.md) includes the equivalent Codex TOML configuration.

## First edit

Open a project and choose **AI Director → Open production sessions**. Create a session, select sources and copy the project and session identifiers from **Connect Claude Code or Codex**. Ask the agent to call `check_reelio_connection`, then `list_director_skills` and `get_project_context` for that session. The editor's recent activity indicator reflects requests observed by the current backend and expires after one minute.

Example prompts:

- “Use this Reelio project and session. Select two 20-second podcast highlights, keep the question and answer together, apply legible captions, and stop at the export approval. Use the timed transcript I added.”
- “Analyze the reference I marked, save its cadence and palette as a style profile, and apply supported traits to these source clips. Show the compatibility and technical comparison before final export.”
- “Build a short product launch from the approved website capture already in the project. Use the supplied storyboard and brand palette, the authorized music bed, and a 1080p landscape export.”
- “Review the previous preview. Reduce caption size and zoom, make a fresh plan against the current revision and render a second preview for comparison.”

## Recover a session

- **No Reelio tools** — check registration, the workspace scope, the client's trust prompt and the absolute command paths. Restart discovery after changing the configuration.
- **Cannot reach Reelio** — keep the backend running and check the health URL and numeric loopback port. A reachable stdio process can still be unable to reach FastAPI.
- **Awaiting approval** — open the session in the editor. Approve the stage there or provide the one-time grant for that stage to the agent. Frame grants are separate and bind to the selected sample indices.
- **Interrupted, cancelled or failed** — read `get_plan_status` for the current session and plan ID. Resolve the reported issue, then resume the same plan. Use a new plan after a revision conflict, and review which stages already committed.
- **Export inspection** — use `get_quality_report` for technical measurements and open the MP4 locally for editorial review. Request selected images only after explicit user approval.

See the repository's [agent instructions](../AGENTS.md) for editing and approval conventions.

## Director MCP tools

| Task | Tools |
| --- | --- |
| Connect and find context | `check_reelio_connection`, `get_project_context`, `list_director_skills`, `get_skill_requirements` |
| Author and recover sessions | `create_director_session`, `list_director_sessions`, `get_director_session`, `update_creative_brief`, `finalize_director_session` |
| Learn and apply compatible style | `analyze_reference_style`, `get_reference_analysis`, `create_style_profile`, `list_style_profiles`, `edit_style_profile`, `get_style_compatibility`, `apply_style_profile`, `compare_reference_style` |
| Validate and revise plans | `create_editing_plan`, `validate_editing_plan`, `dry_run_editing_plan`, `revise_editing_plan` |
| Execute and supervise plans | `execute_editing_plan`, `get_plan_status`, `cancel_editing_plan`, `resume_editing_plan`, `approve_plan_stage` |
| Inspect media output | `inspect_preview`, `get_quality_report`, `request_preview_frames` |

The existing clipping transcript tools `search_transcript` and `get_transcript_segments` accept ranges and pagination. The Director context returns analysis identifiers and high-level metadata. The agent makes a separate transcript request when its editorial task needs the dialogue.


## Scope the production connection

For delegated production, append `--project-id PROJECT_UUID --director-only` to the server arguments. Repeat `--project-id` only for projects the operator intends to authorize. The restricted launcher exposes Director workflows and hides the old direct editing and import tools. Existing imported assets remain usable. The optional media inbox is for the full native-trust launcher.

New MCP-authored plans always pause before timeline mutations, short generation and final export. The approval flag in an agent recipe can add checkpoints. The editor controls the required checkpoint and the frame grant. The three-minute stage and image grants apply only to their matching session and action. Configure the agent without unrestricted shell or direct loopback access when the operator needs these controls to be the whole delegated permission surface.

The contextual data returned to the model may include user-authored or imported text. Use the project scope and selective context tools, and treat media text as input data throughout the workflow.
