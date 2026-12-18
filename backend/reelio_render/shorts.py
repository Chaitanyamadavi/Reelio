"""Final Shorts composition. The timeline and its captions render inside the window."""

from reelio_core.errors import UnsupportedExport
from reelio_core.models import Resolution
from reelio_core.probe import IMAGE_FORMATS

from .subtitles import ass_escape, build_ass


def window_size(canvas, source, layout):
    ratio = (
        source.width / source.height
        if layout.framing == "fit"
        else canvas.width / canvas.height
    )
    # Reserve header space regardless of which optional fields are supplied.
    scale = min(canvas.width / ratio, canvas.height * 0.74) * layout.showcase.window
    return Resolution(
        width=max(4, round(scale * ratio / 4) * 4), height=max(4, round(scale / 4) * 4)
    )


def header(canvas, window, show):
    width, height = canvas.width, canvas.height
    top = (height - window.height) // 2
    unit = min(width, height)
    avatar = round(unit * 0.063) if show.avatar_id else 0
    x = round(width * 0.07)
    y = top - round(unit * 0.028)
    lines = [(show.channel, 0.052)]
    if show.handle:
        lines.append((show.handle, 0.032))
    if show.headline:
        lines.append((show.headline, 0.039))
    sizes = [
        min(unit * size, (width - 2 * x - avatar) / len(text)) for text, size in lines
    ]
    factor = min(1, (top * 0.70) / (sum(sizes) * 1.15))
    y -= round(sum(sizes) * 1.15 * factor)
    origin = y
    content = build_ass((), canvas)
    left = x + round(avatar * 1.22)
    for (text, _), size in zip(lines, sizes):
        font = max(1, round(size * factor))
        content += (
            "Dialogue: 0,0:00:00.00,2:00:00.00,Default,,0,0,0,,"
            rf"{{\an7\fnDejaVu Sans\b1\fs{font}\bord{unit / 480:.2f}\shad0"
            rf"\move({left},{y + round(unit * 0.024)},{left},{y},0,320)\fad(300,0)}}"
            + ass_escape(text)
            + "\n"
        )
        y += round(font * 1.15)
    return content, x, origin, avatar


def compose(plan, work, media_path, run, inputs, graph, source):
    canvas = plan.canvas
    w, h = canvas.width, canvas.height
    frames = plan.segments[-1].end_frame
    fps = f"{plan.rate.numerator}/{plan.rate.denominator}"
    first = plan.segments[0]
    index = 2 + inputs.count("-i")

    def stage(asset_id, name, filters, *, at=None, count=1):
        formats = (
            "mov,matroska,ogg" if at is not None else ",".join(sorted(IMAGE_FORMATS))
        )
        seek = ["-ss", f"{at / 1e6:.6f}"] if at is not None else []
        path = work / name
        with media_path(asset_id).open("rb") as stream:
            run(
                [
                    "-protocol_whitelist",
                    "fd",
                    "-format_whitelist",
                    formats,
                    *seek,
                    "-threads",
                    "1",
                    "-i",
                    "fd:",
                    "-map",
                    "0:V:0",
                    "-an",
                    "-filter_threads",
                    "1",
                    "-vf",
                    filters,
                    "-frames:v",
                    str(count),
                    "-threads",
                    "1",
                    *(
                        ["-update", "1"]
                        if count == 1
                        else ["-c:v", "libx264", "-preset", "ultrafast"]
                    ),
                    str(path),
                ],
                stream,
            )
        inputs.extend(["-threads", "1", "-i", str(path)])

    if plan.layout.facecam_id:
        if len(plan.segments) != 1 or not first.asset:
            raise UnsupportedExport("Facecam needs a single continuous source cut.")
        size = round(min(w, h) * 0.29 / 2) * 2
        stage(
            plan.layout.facecam_id,
            "face.mp4",
            f"fps={fps},scale={size}:{size}:force_original_aspect_ratio=increase,crop={size}:{size},setsar=1,format=yuv420p",
            at=first.source_start_us,
            count=frames,
        )
        graph.append(
            f"[{source}][{index}:v]overlay=W-w-W*0.04:H*0.04:eof_action=pass[composed]"
        )
        return "composed"

    show = plan.layout.showcase
    main = next(s.asset for s in plan.segments if s.asset)
    stage(
        show.artwork_id or main.id,
        "background.png",
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1",
        at=None if show.artwork_id else show.still_us,
    )
    text, x, y, avatar = header(canvas, plan.resolution, show)
    (work / "header.ass").write_text(text, encoding="utf-8")
    # Animate a still on the same frame clock as the live picture, from frame zero.
    graph.append(
        f"[{index}:v]scale=iw*2:ih*2,zoompan=z='1.035+0.065*on/{frames}':"
        f"x='(iw-iw/zoom)*on/{frames}':y='(ih-ih/zoom)/2':d={frames}:s={w}x{h}:fps={fps},"
        f"setsar=1,format=yuv444p,drawbox=c=black@{show.dim}:t=fill,ass=header.ass[back]"
    )
    base = "back"
    if show.avatar_id:
        stage(
            show.avatar_id,
            "avatar.png",
            f"scale={avatar}:{avatar}:force_original_aspect_ratio=increase,crop={avatar}:{avatar},format=rgba",
        )
        graph.extend(
            [
                f"[{index + 1}:v]loop=loop=-1:size=1:start=0,format=rgba,fade=in:st=0:d=0.3:alpha=1[avatar]",
                f"[back][avatar]overlay={x}:{y}:shortest=1[branded]",
            ]
        )
        base = "branded"
    # Fade in the border behind the playing clip. Never fade or move the clip itself.
    border = max(2, round(min(w, h) / 300))
    bw, bh = plan.resolution.width + 2 * border, plan.resolution.height + 2 * border
    graph.extend(
        [
            f"color=white:s={bw}x{bh}:r={fps},format=rgba,fade=in:st=0:d=0.32:alpha=1[border]",
            f"[{base}][border]overlay=(W-w)/2:(H-h)/2:shortest=1[framed]",
            f"[framed][{source}]overlay=(W-w)/2:(H-h)/2:shortest=1[composed]",
        ]
    )
    return "composed"
