# CLI verification

## Automatic runtime upgrade

On Linux x64, a stopped Reelio 0.14.0 runtime upgraded to the bundled 0.15.0 runtime from a local npm tarball. The upgrade installed 32 locked Python packages from an existing cache. A running editor deferred the switch, and a deliberately damaged bundle opened the old runtime and reported the failed integrity check. The installed motion cache setting carried forward, and rollback survived a subsequent launch through the newer wrapper. The original project manifest matched by SHA-256 throughout.

## Combined 0.15.0 review build

The Linux x64 review build on 13 December 2026 included the 13 short-form previews and other bundled homepage media. Its local archive measured 8,478,980 bytes. The test installed the npm wrapper and 32 locked Python packages offline with a pre-populated cache. Chrome played each template, and the gallery had no horizontal overflow at 390 px. The browser test recorded no content policy violations.

The editor imported a synthetic MP4 with a Unicode filename, rendered a 640 × 360 preview and exported a 1920 × 1080 video. FFmpeg decoded both files in full. Each was two seconds long with 60 H.264 frames at 30 fps and AAC audio. The test also checked media byte ranges, project integrity, and out-of-scope denial by the installed MCP bridge. No package was published.

## Phase 13 baseline with 0.13.0

The npm tarball was installed from outside the repository on Ubuntu x64 with an AMD Ryzen 5 5600H and about 5.6 GiB of RAM visible to Linux. The isolated release home and test workspace used spaces and Unicode. The runtime used Node 22.23.4, CPython 3.12.3, uv 0.13.12, FFmpeg 6.1.1 and a preinstalled Chrome for Testing 153. The compatibility probe also exercised NVENC successfully on this host. The editor verification used Eco mode.

### Clean installation and editing

- Installed `reelio-0.13.0.tgz` with npm into a temporary prefix. Ran the doctor and installed a fresh core environment and a separate fresh environment with the Python extras and Remotion. Tested the configurable scope through `npm exec` with a local scoped tarball.
- Loaded the compiled editor in Chromium from the same loopback origin as the API. Created a project, imported synthetic moving footage with a tone, added a timeline clip, and checked byte-range media streaming and project integrity.
- Encoded and measured a 640 × 360 preview and a 1920 × 1080 final MP4. Both contained 60 video frames at 30 fps, two seconds of duration and AAC audio. A separate lower-third preview exercised the packaged Remotion source and locally installed renderer.
- Connected through the packaged stdio bridge. Verified health, listed the single scoped project, created a Director session, read its context and rejected an out-of-scope request. Also verified authenticated Codex health and project discovery using only those two preapproved client tools. The first non-interactive attempt was held by Codex's own approval setting. Verified Codex configuration preview, add, inspection, backup and removal in an isolated config home. Verified Claude Code project configuration and backup handling. An authenticated Claude Code client was unavailable.
- Verified managed shutdown and relaunch, resumed a partial upload after a supervisor crash, rejection of an occupied port while preserving its listener, failed and interrupted setup recovery, wrong-digest rejection, schema incompatibility rejection, upgrade to a second tarball, rollback, uninstall and reinstall. Compared project manifest, imported media and completed exports by SHA-256 across the lifecycle.

### Installation and startup measurements

Elapsed measurements are from individual runs on the local verification host. Startup means an available editor/API socket with verified health. These are process-cold measurements without flushing the OS file cache.

| Measure | Result |
| --- | ---: |
| npm package, compressed | About 600 KiB |
| npm package, unpacked | About 2.06 MiB |
| Core Python wheels, compressed | 9.62 MiB |
| Python wheels with all extras, compressed | 254.95 MiB total |
| Renderer npm cache content after first setup | 91.2 MiB |
| Core Python environment, installed apparent size | 30.2 MiB |
| Python environment with all extras, installed apparent size | 785.9 MiB |
| Optional renderer dependencies, installed apparent size | 276.5 MiB |
| First core setup with a fresh cache | 6.98 s |
| First setup with all extras and the renderer, fresh caches | 145.16 s |
| First successful core startup | 1.51 s |
| Restart after graceful stop | 1.72 s |
| Launch against an already-running instance | 0.07 s |
| First startup with all optional runtime components | 1.61 s |
| Idle supervisor and API over 10 s | 0.10% of one logical core, 123.1 MiB combined RSS |
| Graceful shutdown, idle | 0.54 s |

Python download estimates sum the matching locked wheel sizes. npm cache size includes content and registry response metadata. Timings exclude the separately installed tools and model weights. Setup downloaded zero model bytes. The separately provisioned segmentation file is 250,177 bytes. The existing Whisper tiny test cache held approximately 74.6 MiB of model data and metadata. Download and installed sizes depend on platform and optional profile.

### Security and publication

The 0.13.0 package contained its CLI, compiled frontend and font, Python source and lock, renderer source and npm lock, installation documentation, and license notices. Inspected entries contained no development environments, node_modules, local settings, credentials, user projects, demo videos, browser or FFmpeg binaries, or weights. Setup uses fixed registries, locked hashes, wheel-only Python installs and disabled npm lifecycle scripts. Explicit tarball updates require an independently supplied SHA-512 and validation before changing the selected generation.

The editor retains Phase 12 Host, Origin, upload and approval policies. The supervisor binds only to loopback, checks a private per-launch token for lifecycle commands, and terminates only its owned child. The operation lease releases with its process. No lifecycle command signals a third-party listener or edits user project files.

Linux x64 is the verified platform. macOS, Windows and ARM64 need native tests, including browser launch, process ownership, filesystem semantics and optional wheels. Some optional runtimes and data have separate license requirements. Public release still requires a verified npm namespace, Remotion eligibility and any reporting obligations, FFmpeg/Chromium redistribution and codec review where applicable, exact model terms and the relevant third-party notices. [Phase 12 dependency inventory](dependency-inventory.md) · [Phase 12 release readiness](release-readiness.md)
