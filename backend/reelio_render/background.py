"""Portrait composition on the segment clock, before grades and typography."""

from math import floor

import numpy as np

from reelio_core.errors import UnsupportedExport
from reelio_core.probe import IMAGE_FORMATS
from reelio_core.visual_models import VideoBackground


def geometry(settings, source, width, height, framing=None):
    if not source:
        raise UnsupportedExport("The primary video has no known dimensions.")
    manual = framing and framing.mode == "manual"
    fit = min(width / source.width, height / source.height) * (
        framing.scale if manual else settings.scale
    )

    # Align half-pixel ties with Math.round in the live canvas.
    def even(value):
        return floor(value / 2 + 0.5) * 2

    w = max(2, even(source.width * fit))
    h = max(2, even(source.height * fit))
    if manual:
        return (
            w,
            h,
            even((width - w) / 2 + framing.x * width),
            even((height - h) / 2 + framing.y * height),
        )
    x = round((width - w) * settings.foreground_x / 2) * 2
    y = round((height - h) * settings.foreground_y / 2) * 2
    return w, h, x, y


def _rgb(color):
    return tuple(bytes.fromhex(color[1:]))


def _decoration(work, bg, width, height, rect):
    # Static geometry is evaluated once, never with a per-pixel expression on
    # every frame. Both the key and the rim use the same signed distance.
    w, h, x, y = rect
    radius = min(w / 2, h / 2, bg.radius * width)
    yy, xx = np.ogrid[:height, :width]
    dx = np.abs(xx.astype("f") + 0.5 - x - w / 2) - w / 2 + radius
    dy = np.abs(yy.astype("f") + 0.5 - y - h / 2) - h / 2 + radius
    distance = (
        np.hypot(np.maximum(dx, 0), np.maximum(dy, 0))
        + np.minimum(np.maximum(dx, dy), 0)
        - radius
    )
    if radius:
        mask = np.clip(0.5 - distance[max(y, 0) : y + h, max(x, 0) : x + w], 0, 1)
        h, w = mask.shape
        (work / "corners.pgm").write_bytes(
            f"P5\n{w} {h}\n255\n".encode() + (mask * 255).astype("uint8").tobytes()
        )
    if bg.shadow or bg.border:
        pixels = np.zeros((height, width, 4), dtype=np.uint8)
        if bg.shadow:
            pixels[:, :, 3] = np.where(
                distance > 0,
                255 * bg.shadow * np.exp(-0.5 * (distance / (width * 0.035)) ** 2),
                0,
            )
        if bg.border:
            inside = (distance <= 0) & (distance >= -width * bg.border)
            pixels[inside] = (*_rgb(bg.border_color), 255)
        (work / "rim.pam").write_bytes(
            f"P7\nWIDTH {width}\nHEIGHT {height}\nDEPTH 4\nMAXVAL 255\nTUPLTYPE RGB_ALPHA\nENDHDR\n".encode()
            + pixels.tobytes()
        )


def compose_background(plan, segment, work, media_path, first_input):
    bg = plan.background or VideoBackground(mode="solid", color="#000000")
    width, height = plan.resolution.width, plan.resolution.height
    rect = geometry(bg, segment.asset.resolution, width, height, segment.framing)
    w, h, x, y = rect
    rate = f"{plan.rate.numerator}/{plan.rate.denominator}"
    inputs = []

    def extra(path, *options):
        index = first_input + inputs.count("-i")
        inputs.extend([*options, "-threads", "1", "-i", str(path)])
        return f"[{index}:v:0]"

    if bg.mode in ("blur", "fill", "mirror"):
        # Split only after trim and frame-rate normalization. Both branches
        # consume the very same frame, even across fractional-rate edits.
        graph = ["split=2[front][back]"]
        base = "[back]"
    else:
        graph = ["null[front]"]
        if bg.mode in ("image", "video", "still"):
            options = ["-protocol_whitelist", "file", "-format_whitelist"]
            if bg.mode == "still":
                options += ["mov,matroska,ogg", "-ss", f"{bg.still_us / 1e6:.6f}"]
            elif bg.mode == "video":
                offset = float(segment.start_frame / plan.rate) % (
                    plan.background_duration / 1e6
                )
                options += [
                    "mov,matroska,ogg",
                    "-stream_loop",
                    "-1",
                    "-ss",
                    f"{offset:.9f}",
                ]
            else:
                options += [",".join(sorted(IMAGE_FORMATS))]
            base = extra(media_path(bg.asset_id), *options)
        else:
            first, last = (
                _rgb(bg.color),
                _rgb(bg.color_end if bg.mode == "gradient" else bg.color),
            )
            path = work / "gradient.ppm"
            rows = np.linspace(first, last, height, dtype=np.uint8).repeat(2, axis=0)
            path.write_bytes(f"P6\n2 {height}\n255\n".encode() + rows.tobytes())
            base = extra(path)
        if bg.mode == "video":
            base += f"setpts=PTS-STARTPTS,fps={rate}:start_time=0,"
        else:
            # Changing only PTS leaves the image demuxer's default 25 fps
            # on the main overlay link and rounds fractional frame timestamps.
            base += f"setpts=PTS-STARTPTS,loop=loop=-1:size=1,fps={rate}:start_time=0,"
        base += f"trim=end_frame={segment.frames},settb=expr={plan.rate.denominator}/{plan.rate.numerator},setpts=N,"
    blur = bg.blur if bg.mode not in ("fill", "solid", "gradient") else 0
    # Downsample only the blurred layer. Crop before zooming to bound memory.
    factor = 4 if blur >= 25 else 2 if blur >= 8 else 1
    bw, bh = (
        max(2, round(width / factor / 2) * 2),
        max(2, round(height / factor / 2) * 2),
    )
    if bg.mode not in ("solid", "gradient"):
        if bg.mode == "mirror":
            base += "hflip,"
        base += (
            f"crop=w='max(2,min(iw,ih*{width}/{height})/{bg.zoom})':"
            f"h='max(2,min(ih,iw*{height}/{width})/{bg.zoom})':"
            f"x=(iw-ow)*{bg.x}:y=(ih-oh)*{bg.y}:exact=1,"
        )
    base += f"scale={bw}:{bh},setsar=1,format=yuv444p"
    if blur:
        base += f",gblur=sigma={blur * bw * 0.00055:.6f}:steps=3"
    if factor > 1:
        base += f",scale={width}:{height}"
    gain = bg.opacity * bg.brightness
    base += f",lutyuv=y='(val-16)*{gain}+16':u='(val-128)*{gain * bg.saturation}+128':v='(val-128)*{gain * bg.saturation}+128'[canvas]"
    graph.append(base)
    # Clip the source window before scaling. A 5x manual zoom must not allocate
    # a 5x UHD surface, even for extreme portrait-to-landscape conversions.
    foreground = "[front]"
    if segment.framing and segment.framing.mode == "manual":
        ox, oy = max(0, -x), max(0, -y)
        vw, vh = min(width, x + w) - max(0, x), min(height, y + h) - max(0, y)
        if vw <= 0 or vh <= 0:
            graph.extend(["[front]nullsink", "[canvas]format=yuv420p"])
            return inputs, ";".join(graph)
        foreground += f"format=yuv444p,crop=w='max(1,round(iw*{vw}/{w}))':h='max(1,round(ih*{vh}/{h}))':x=iw*{ox}/{w}:y=ih*{oy}/{h}:exact=1,"
        w, h, x, y = vw, vh, max(0, x), max(0, y)
    foreground += f"scale={w}:{h},setsar=1,format=yuv444p"
    if segment.camera and segment.camera.keyframes:
        from .camera import camera_filters

        camera = segment.camera.model_copy(update={"framing": "fit"})
        foreground += (
            ","
            + camera_filters(camera, w, h, plan.rate, segment.source_start_us, w / h)
            + ",format=yuv444p"
        )
    if bg.contrast != 1:
        foreground += f",eq=contrast={bg.contrast}"
    if bg.radius or bg.shadow or bg.border:
        _decoration(work, bg, width, height, rect)
    if bg.radius:
        graph.append(foreground + "[sharp]")
        foreground = "[sharp]" + extra(work / "corners.pgm") + "alphamerge"
    graph.append(foreground + "[window]")
    output = f"[canvas][window]overlay=x={x}:y={y}:shortest=1:format=yuv444"
    if bg.border or bg.shadow:
        graph.append(output + "[mounted]")
        output = "[mounted]" + extra(work / "rim.pam") + "overlay=format=yuv444"
    graph.append(output + ",format=yuv420p")
    return inputs, ";".join(graph)
