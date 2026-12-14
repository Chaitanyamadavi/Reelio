# Single-pass caption renders

Reelio can draw foreground captions while it scales or reframes a single video segment. The segment starts at frame zero on the timeline and may be trimmed in the source. FFmpeg draws the captions after the frame clock, camera and trim filters. The final mux copies the H.264 stream and mixes the audio. Timelines with gaps, multiple segments, visual layers, motion graphics or depth effects keep the final compositing step.

## Measurements on 13 December 2026

A six-second 1920 × 1080 project uses a 1280 × 720 moving test chart trimmed by 500 ms, three timed captions and a tone. The benchmark uses the performance profile on Linux x64. Software uses four encoder threads. Hardware uses a GeForce GTX 1650. Times, largest child peak resident memory, and bytes are medians from three alternating runs per encoder and path. Child CPU seconds include all rendering subprocesses. Memory measures the largest individual child, excluding device memory. Timing covers plan construction and rendering through the final mux. It excludes fixture creation and verification.

| Encoder and path | Elapsed seconds | Child CPU seconds | Peak child MiB | MP4 bytes | Mean SSIM |
| --- | ---: | ---: | ---: | ---: | ---: |
| libx264, two encodes | 2.471 | 10.787 | 270.3 | 3,931,272 | 0.993437 |
| libx264, one encode | 1.472 | 5.373 | 257.8 | 4,315,471 | 0.995317 |
| NVENC, two encodes | 2.206 | 6.792 | 249.4 | 8,602,332 | 0.994997 |
| NVENC, one encode | 1.215 | 1.494 | 236.1 | 11,102,551 | 0.998744 |

A separate quality run compared all 180 decoded frames against the scaled source with the same libass text applied before compression. The single encode retained more picture detail by this measure. Its files grew by 9.8% with libx264 and 29.1% with NVENC on the moving chart. Every file measured six seconds at 30 fps with AAC audio and the same decoded PCM SHA-256. Other material and hardware will vary.

Run each command with a fresh output path. The optional hardware run requires working NVENC and fails explicitly if unavailable. For a baseline comparison run the same script with PYTHONPATH pointing to the backend at `9255e1f`.

```sh
PYTHONPATH="$PWD/backend" uv run --directory backend --locked python ../scripts/benchmark_captions.py /tmp/reelio-software.mp4
PYTHONPATH="$PWD/backend" uv run --directory backend --locked python ../scripts/benchmark_captions.py /tmp/reelio-hardware.mp4 --nvenc
```
