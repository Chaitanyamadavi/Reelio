# Reelio creation and draft review

For generated footage, motion graphics and manual takes, choose a workflow in the [Generation studio](generative-video.md). The director below remains available for planning and animating layered scenes.

## Choose a director

Open **Create Video** and enter a brief, add local media, or do both. **Local rules** produces a starting board without network access. It splits text and picks existing templates. It does not run a language model. Select an installed director for a model-written board. Review the outgoing text and approve that request once. A retry is a separate request. Project IDs, file paths, frames, audio and source files are excluded. Short proposals include the displayed caption excerpts and timing. The client also receives a fixed instruction and the requested response schema. Provider use is subject to the account's terms and quota.

| Director | Integration and permissions | Cost and availability |
| --- | --- | --- |
| [Codex](https://developers.openai.com/codex/noninteractive/) | Reelio runs ephemeral structured output with a read-only sandbox, no shell tool, no apps, disabled search and no interactive escalation. | Uses the signed-in account. [Plan limits and credits](https://developers.openai.com/codex/pricing/) vary. Verified on this machine with a six-second synthetic sunrise brief. |
| [Claude Code](https://code.claude.com/docs/en/cli-reference) | The existing adapter uses structured JSON, an empty tool set and strict empty MCP configuration. Only an authenticated client is selectable for sending. | [Usage and cost](https://code.claude.com/docs/en/costs) depend on the account. No local client was available for a live check. |
| [Antigravity CLI](https://antigravity.google/docs/cli/headless/) | Headless mode supports structured responses and permission policies. The CLI was unavailable here. Reelio has no tested adapter enforcing equivalent isolation, so it is excluded from the sender. | [Account limits and credits](https://antigravity.google/docs/plans/) vary. |

Reelio validates the response before displaying it. It cannot know the exact charge in advance for a signed-in CLI. No director receives direct filesystem access from the editor. For API and MCP work, the project timeline revision remains authoritative. The existing scene and clipping tools read the saved board, generated drafts, layouts and editable scene layers. Browser approval is still required for sending a suggestion request or committing a reviewed short proposal.

## Assemble a video

Each scene has duration, visual notes, on-screen copy, movement, audio direction, soundtrack and tool. Visual and sound notes are direction for the user or agent. Only explicit layers and assigned audio play. FFmpeg creates simple animated text on black. Remotion animates scene layers, with FFmpeg encoding the final MP4. Layered shots require the optional renderer and a local Chrome installation. For simulated physics or detailed geometry, use Blender offline and import a finished shot. Three.js is better suited to scenes needing interactive camera control or real-time web rendering. Neither engine is required by the native title workflow.

Approve imported or illustrated frames before assembly. **Animate shot** assembles the board and renders only the selected scene. **Assemble & preview** renders the sequence. To revise one shot, edit its card or use **Revise scene**. Local retry uses the supplied text and changes the treatment. A connected director can propose a replacement after approval. Reassembly keeps unchanged scenes and offsets later scenes when timing changes. **Open editable timeline** exposes the project's scene controls. **Export MP4** explicitly starts the final encode. Unsaved board changes in the creation page are local to that view.

## Footage provider comparison

No paid footage service is enabled. The test environment had no configured footage API credentials. **Draw silhouette** creates an original geometric stand-in, and **Illustrate landscape** composites an approved local reference over an illustrated background. These are local placeholders for testing identity reuse and animation. They incur no provider charge. Real character consistency and account eligibility have not been measured.

| Candidate | Reference workflow | Indicative cost and data handling |
| --- | --- | --- |
| Google Cloud Veo | [Subject references](https://cloud.google.com/vertex-ai/generative-ai/docs/video/use-reference-images-to-guide-video-generation) support up to three pictures of one subject on compatible models. Confirm model and region access before use. | [Veo 3.1 pricing](https://cloud.google.com/model-garden/pricing) lists USD 0.20 per second for 720p/1080p video and USD 0.40 with audio. Prompts and reference files would go to Google Cloud. [Governance and retention](https://cloud.google.com/vertex-ai/generative-ai/docs/data-governance) include service-specific exceptions. |
| Runway Dev | [Gen-4 References](https://help.runwayml.com/hc/en-us/articles/40042718905875-Creating-with-Gen-4-Image-References) can guide consistent character stills. Use approved keyframes with a compatible [image-to-video model](https://docs.dev.runwayml.com/guides/models/). Requires API access and credits. | [Published rates](https://docs.dev.runwayml.com/guides/pricing/) list USD 0.01 per credit. For example, Kling 3.0 standard without audio costs nine credits per second. Still generation is separate. Uploaded content and prompts are processed under [Runway's privacy policy](https://runwayml.com/privacy-policy). Confirm retention terms for the specific service and account. |

Prices are examples, not job quotes. A future live adapter should disclose the actual model, input files, duration, current quote and data handling for each job and require explicit approval. The current workflow makes no external footage calls.

## Review shorts

Choose a category and compatible template. A saved transcript, local speech model or timed subtitle import enables captions. JSON cues accept ordered word timestamps in microseconds. SRT and VTT use phrase timings. Detection scores are heuristics, not semantic classifications of emotions. The page shows evidence, lower-confidence picks and shortfalls.

**Edit with Agent** opens one local draft, independent of its existing proxy. A proposal uses a temporary snapshot. **Apply edit** requires a playable preview of that exact treatment and revision. **Undo edit** restores the preceding timeline. **Captions & motion** can style all cues, a subset or one word. **Use camera** retains the timeline camera. Fit, Fill, caption placement and safe-area guides are available in review. Original quality retains the source canvas. Formatted previews and exports use the same caption clock and composition.
