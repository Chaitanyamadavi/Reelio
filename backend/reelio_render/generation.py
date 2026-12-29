"""Local scene renderer and metadata-free inputs for image/video model graphs."""

import hashlib
import textwrap
from time import monotonic

from reelio_core.errors import InvalidEdit
from reelio_core.probe import PROBE_FORMATS

from .ffmpeg import _run

FORMATS = ",".join(sorted(PROBE_FORMATS))
COMMON = ["-filter_threads", "1", "-filter_complex_threads", "1"]
OUTPUT = [
    "-map_metadata",
    "-1",
    "-map_chapters",
    "-1",
    "-threads",
    "1",
    "-c:v",
    "libx264",
    "-crf",
    "18",
    "-preset",
    "veryfast",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
]


def visual_input(path, offset=0):
    return [
        "-threads",
        "1",
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        FORMATS,
        *(["-ss", str(offset / 1000)] if offset else []),
        "-i",
        str(path),
    ]


def prepare_upload(ffmpeg, work, name, path, kind, shot):
    """Only send a bounded, silent, visually re-encoded derivative."""
    video = kind == "video"
    dest = work / (name + (".mp4" if video else ".png"))
    args = [
        *COMMON,
        *visual_input(path, shot.offset_ms if video else 0),
        "-map",
        "0:V:0",
        "-an",
        "-sn",
        "-dn",
        "-map_metadata",
        "-1",
        "-vf",
        "scale=1280:1280:force_original_aspect_ratio=decrease:force_divisible_by=2",
    ]
    args += (
        ["-t", str(shot.seconds), "-r", "24", *OUTPUT]
        if video
        else ["-frames:v", "1", "-threads", "1", "-c:v", "png"]
    )
    _run(ffmpeg, [*args, str(dest)], monotonic() + 120, watch=work)
    if dest.stat().st_size > 64 * 1024**2:
        raise InvalidEdit("Choose a shorter source for the model input.")
    return dest


def render_scene(ffmpeg, work, action, resolution, media, report, generated=None):
    """One scene becomes an ordinary seekable MP4. Values in filters are typed.
    All user copy is read as literal text from a separate file.
    """
    shot = action.shot
    if shot.battle and shot.engine == "motion":
        from .battle import render_battle

        return render_battle(ffmpeg, work, shot, resolution, report)
    continuity = action.continuity
    kind = shot.workflow
    w, h = resolution
    seconds = shot.seconds
    length = seconds * 24
    args = list(COMMON)
    graph = []
    inputs = 0

    def source(path, offset=0):
        nonlocal inputs
        index = inputs
        inputs += 1
        args.extend(visual_input(path, offset))
        return index

    fit = f"scale={w}:{h}:force_original_aspect_ratio=decrease:force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2:color=0x101321,setsar=1"
    fill = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
    timing = f"setpts=PTS-STARTPTS,fps=24,tpad=stop_mode=clone:stop_duration={seconds},trim=duration={seconds}"

    def backdrop():
        if shot.background_id or generated:
            i = source(generated or media[shot.background_id])
            return f"[{i}:v:0]{fill},{timing}"
        seed = (continuity.seed + shot.variant) % 2147483647
        # Keep the palette across cuts while varying the direction of the light.
        angle = int(
            hashlib.sha256((continuity.direction + shot.prompt).encode()).hexdigest()[
                :6
            ],
            16,
        )
        return (
            f"gradients=s={w}x{h}:r=24:d={seconds}:n=3:c0=0x101328:c1=0x{continuity.accent[1:]}:c2=0x091224"
            f":type=linear:x0={angle % max(1, w // 3)}:y0=0:x1={w}:y1={h}:seed={seed}:speed=0.08"
        )

    base = shot.take_id or shot.source_id
    audio = None
    if (generated and kind != "replace") or shot.take_id:
        i = source(generated or media[base], 0 if generated else shot.offset_ms)
        picture = f"[{i}:v:0]{fit},{timing}"
        # The model receives silent frames. Keep the original soundtrack local
        # and align it to the same frame window for video stylization.
        audio = (
            source(media[base], shot.offset_ms)
            if generated and kind == "stylize"
            else i
        )
    elif kind == "replace":
        bg = backdrop()
        audio = source(media[base], shot.offset_ms)
        graph.extend(
            [
                bg + "[bg]",
                f"[{audio}:v:0]{fill},{timing},format=rgba,colorkey=0x{shot.key_colour[1:]}:0.24:0.10[fg]",
            ]
        )
        picture = "[bg][fg]overlay=shortest=1"
    elif base:
        audio = source(media[base], shot.offset_ms)
        if kind == "stylize":
            grade = {
                "ink": "edgedetect=low=0.05:high=0.25:mode=colormix",
                "mono": "hue=s=0,eq=contrast=1.16",
                "vivid": "eq=saturation=1.6:contrast=1.1",
                "cinema": "colorbalance=rs=-0.08:bs=0.12:rh=0.12:bh=-0.08,vignette",
            }[shot.style]
            picture = f"[{audio}:v:0]{fit},{timing},{grade}"
        else:
            panel = kind in ("product", "promo", "screenshot")
            width, height = (
                (int(w * 0.84) // 2 * 2, int(h * 0.68) // 2 * 2) if panel else (w, h)
            )
            move = {
                "push": f"1+0.12*on/{length}",
                "pull": f"1.12-0.12*on/{length}",
                "pan": "1.09",
                "still": "1",
            }[shot.movement]
            pan = (
                f"(iw-iw/zoom)*on/{length}"
                if shot.movement == "pan"
                else "(iw-iw/zoom)/2"
            )
            # Bound the input surface before zoompan, including very large screenshots.
            picture = (
                f"[{audio}:v:0]scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x121627,setsar=1,{timing},"
                f"zoompan=z='{move}':x='{pan}':y='(ih-ih/zoom)/2':d=1:s={width}x{height}:fps=24"
            )
            if panel:
                graph.extend(
                    [
                        backdrop() + "[bg]",
                        picture + ",drawbox=color=white@0.6:t=2[panel]",
                    ]
                )
                position = (
                    "(H-h)*0.32" if kind != "product" else "(H-h)*0.32+8*sin(t*3)"
                )
                picture = f"[bg][panel]overlay=x=(W-w)/2:y='{position}':shortest=1"
    else:
        picture = backdrop()

    if continuity.reference_id and shot.engine == "motion":
        i = source(media[continuity.reference_id])
        graph.extend(
            [
                picture + "[scene]",
                f"[{i}:v:0]scale={w // 6}:{h // 6}:force_original_aspect_ratio=decrease[mark]",
            ]
        )
        picture = "[scene][mark]overlay=W-w-W*0.04:H*0.05"
    if shot.engine == "motion" and kind in (
        "text",
        "product",
        "promo",
        "intro",
        "outro",
    ):
        lines = textwrap.wrap(shot.prompt, width=26 if w >= h else 18)
        if len(lines) > 4:
            raise InvalidEdit(
                "Use shorter display copy or split the text into more scenes."
            )
        (work / "title.txt").write_text("\n".join(lines), encoding="utf-8")
        panel = kind in ("product", "promo")
        size = min(
            int(w / (max(map(len, lines)) * 0.84 + 2)),
            int(h * (0.16 if panel else 0.52) / len(lines) / 1.4),
            int(h * 0.135),
        )
        y = "h*0.89-text_h/2" if panel else "(h-text_h)/2"
        offset = "0" if kind == "outro" else "h*0.08*max(0,1-t/0.6)"
        alpha = f"min(1,max(0,({seconds}-t)*2))" if kind == "outro" else "min(1,t*3)"
        picture += (
            f",drawtext=textfile=title.txt:expansion=none:fontsize={max(10, size)}:fontcolor=white:"
            f"shadowcolor=black@0.7:shadowx=2:shadowy=3:x=(w-text_w)/2:y='{y}+{offset}':alpha='{alpha}'"
        )
    if kind in ("intro", "outro") and shot.engine == "motion":
        picture += f",fade=t=in:d=0.45,fade=t=out:st={seconds - 0.45}:d=0.45"
    graph.append(picture + ",format=yuv420p[out]")
    args += ["-filter_complex", ";".join(graph), "-map", "[out]"]
    if audio is not None:
        args += [
            "-map",
            f"{audio}:a:0?",
            "-c:a",
            "aac",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-af",
            "asetpts=PTS-STARTPTS,apad",
        ]
    dest = work / "scene.mp4"
    args += ["-t", str(seconds), *OUTPUT, str(dest)]
    _run(
        ffmpeg,
        args,
        monotonic() + 300,
        cwd=work,
        watch=work,
        on_time=lambda us: report(
            "Rendering scene", 55 + int(40 * us / (seconds * 1e6))
        ),
    )
    return dest
