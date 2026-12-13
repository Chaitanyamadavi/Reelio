# Install Reelio locally

Reelio runs in your browser. The editor, projects and rendering run on your computer. Codex and Claude Code are optional and use their own accounts and connectivity.

## System requirements

- Node.js 22.13+ within 22.x, 24.x, or 26+, with npm
- CPython 3.12 and Astral uv, installed separately
- FFmpeg and FFprobe. Use a build with the `fd` protocol, libx264, AAC and the libass subtitles filter.
- Chrome or Chromium. Browser capture and Remotion use an existing executable. A headless shell can be passed by absolute path.
- A local filesystem, 4 GiB of RAM recommended at minimum, and free space for the runtime and your media. Higher-resolution work needs additional RAM and space.
- Ubuntu Linux x64 is the verification platform. macOS and Windows, and all ARM64 combinations, require verification. Some optional Python packages may lack wheels for your platform.

Use packages from your OS or the vendor. Reelio does not download Python, uv, FFmpeg, or Chromium. Run `reelio doctor` for a version, codec, free-space, memory and NVENC report. The report also lists which optional agent executables are on PATH. Use your client’s sign-in flow before opening a natural-language edit. GPU encoding is optional. Pass an absolute executable to `--python`, `--uv`, `--ffmpeg`, `--ffprobe`, or `--chrome` to use a specific installation. Cache and executable selections are stored with the active runtime generation.

## Install a local tarball

From a source checkout, maintainers can run `npm ci` and `npm run pack:cli`. The default output is `artifacts/cli-distribution/reelio-0.15.0.tgz`. The pack command takes an optional output directory and supports `REELIO_PACKAGE_NAME=@your-scope/reelio` and `REELIO_PACKAGE_VERSION=0.14.0`. The executable is always `reelio`. Obtain the tarball and its trusted checksum from your distributor.

```sh
npm install --global --ignore-scripts ./reelio-0.15.0.tgz
reelio doctor
reelio setup --approve-downloads
reelio
```

Without a global installation:

```sh
npm exec --ignore-scripts --package ./reelio-0.15.0.tgz -- reelio
```

For a future published package, the proposed short form is `npx reelio`. Use `npx --package @your-scope/reelio reelio` for a scoped name. Use either registry form only after confirming the publisher and package. Reelio has not published or claimed these names.

The launcher shows where dependencies are installed and asks before downloading. For unattended setup use `--approve-downloads`. Core setup installs only locked Python wheels. To add capture, speech transcription, OpenCV camera tracking and LiteRT segmentation, use `reelio setup --extended --approve-downloads`. To enable Remotion, review the [Remotion terms](https://www.remotion.dev/docs/license), then use `reelio setup --renderer --accept-remotion --approve-downloads` if you are authorized. Add both flags in the same setup to install both groups. Run `reelio setup --repair` to rebuild the environment in a new generation. Use `--offline` in place of `--approve-downloads` when the locked wheels and npm artifacts are already cached. Setup cannot fall back to building packages or fetching interpreters.

Offline editing and rendering use the existing local runtime, source media and cached models. Optional speech or segmentation features require separately approved model acquisition in the editor when weights are missing. The official segmentation file is 250,177 bytes and is checked against its pinned SHA-256. Whisper sizes vary by model. Agent requests, uncached model acquisition, web capture of remote sites, and npm registry checks need connectivity.

## Local storage

| Location under Reelio home | Contents |
| --- | --- |
| `apps/<version>_<id>/app` | Python modules, compiled frontend, renderer sources and optional locked npm dependencies |
| `apps/<version>_<id>/venv` | Isolated CPython environment for that generation |
| `projects/<UUID>/project.json` | User settings, timeline and edit history |
| `projects/<UUID>/media/` | Imported source media |
| `projects/<UUID>/exports/` | Completed videos, previews and managed transient motion cache |
| `projects/<UUID>/visual/` | Visual analysis and managed mask cache |
| `models/` | Whisper cache and pinned segmentation weights |
| `config/`, `state/` | Separate configuration and internal state |
| `cache/` | Reelio-only setup download caches |
| `logs/` | Backend log and previous rotated log |

Defaults are `${XDG_DATA_HOME:-$HOME/.local/share}/reelio` on Linux, `~/Library/Application Support/Reelio` on macOS, and `%LOCALAPPDATA%\Reelio` on Windows. Use `--home PATH` or `REELIO_HOME` consistently to select a separate installation and project root. Use a directory owned by your user with group and public write access disabled. Back up your projects and media outside the app.

Set `--motion-cache-mib` (default 512) and `--mask-cache-mib` (default 256) on `setup` to cap the engine-managed caches. The engine evicts old entries under those limits. `reelio cache clean --yes` clears the dependency download caches while stopped. It leaves projects, exports and model assets in place.

## Launch, diagnose and stop

`reelio` opens the homepage. `reelio --editor` opens the project workspace and `reelio --project UUID` opens a specific project. Use `reelio start --port 0` for a system-selected port without a browser, or set another loopback port. If a preferred port is busy, use an unused port. `reelio status` prints the current URL and health. `reelio logs` shows the end of the backend log. `reelio version` lists the selected runtime and component versions.

Use `reelio stop` after editing and rendering have finished. `reelio stop --force` permits shutdown with work underway. A loopback supervisor owns shutdown and signals only its Python child. Browser origins, MCP approvals and the single-writer project lease are enforced by the backend. Run one server per project root.

## Connect an agent

For browser-led editing, choose a style or start a new edit, import footage and an optional local reference, then select a signed-in Codex or Claude Code client. Confirm what the client can use and approve the edit and final export in Reelio.

The advanced MCP setup below remains available for directing projects from an external agent. Check the displayed configuration, then repeat with `--yes`.

```sh
reelio mcp setup codex --project-id YOUR_PROJECT_UUID
reelio mcp setup claude --workspace /absolute/agent/workspace --project-id YOUR_PROJECT_UUID
reelio mcp status
reelio mcp remove codex --yes
```

Codex uses its official MCP CLI and a stable launcher in Reelio home. Claude Code uses its project-scoped `.mcp.json` and prompts for approval in the client. Existing configurations are backed up where present, and other MCP entries are preserved. A server named `reelio` from another installation must be resolved explicitly. Run Reelio before starting the agent. You can authorize multiple projects with repeatable `--project-id`. With no media roots, the launcher enables Director-only mode. With repeatable `--media-root /absolute/path`, it enables scoped direct tools and imports from the supplied directories. Approve plan changes and export in the editor, and grant only the preview indices you intend to expose. See the source repository's agent onboarding guide for the approval workflow.

## Update and uninstall

Install a newer launcher from your trusted Reelio npm package or local tarball. The next `reelio` or `reelio start` detects the newer bundled release after the editor stops. Reelio verifies the bundle, builds a separate runtime with your existing settings, and switches only after it can read your project manifests. Automatic staging uses the local cache by default. If dependencies are missing, the existing runtime still opens and you can retry after stopping it with `reelio start --approve-downloads`. A rollback holds the selected runtime until you install a launcher newer than the version you rolled back from and the launcher you used to roll back. Use explicit setup or a trusted tarball to override that threshold.

```sh
reelio stop
reelio update
reelio update --from ./reelio-next.tgz --sha512 TRUSTED_HEX_DIGEST --yes --approve-downloads
reelio update --rollback --yes
reelio uninstall --yes
```

The explicit tarball update requires a stopped editor, a package with the installed name, and its SHA-512 from an independent trusted channel. `update --check-registry` reports metadata for the configured npm name. Rollback also requires a stopped editor.

Uninstall removes the app runtimes and preserves projects, source media, runtime preferences, setup caches, models, exports and logs. Run `reelio cache clean --yes` separately to clear dependency archives. Remove optional MCP entries separately using the same home and workspace. If installed globally, remove the npm wrapper with `npm uninstall --global NAME` using the package name you installed.

## Licensing and public distribution

The tarball uses the repository's Apache-2.0 license and includes notices for bundled frontend libraries and Geist. It includes the curated Reelio skill examples and their attribution. User media and other development footage stay outside the package. Python wheels and Remotion are acquired separately from their locked registries. Linux FFmpeg, Chromium and model weights are separately provisioned. Remotion usage eligibility and reporting, browser and FFmpeg binary redistribution and notices, codec obligations, exact model weight terms, and full platform validation remain public-release gates. See the source repository’s Phase 12 dependency inventory and release-readiness report for those gates. Local package tests and performance measurements are recorded in the Phase 13 CLI verification report.
