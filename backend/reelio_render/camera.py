from fractions import Fraction
from math import pi

from reelio_core.camera_models import CameraEffect, Ease


def _interpolation(style: Ease, ratio: str) -> str:
    if style == "ease_in":
        return f"pow({ratio},2)"
    if style == "ease_out":
        return f"(1-pow(1-{ratio},2))"
    if style == "ease_in_out":
        return f"(pow({ratio},2)*(3-2*{ratio}))"
    return ratio


def value_expression(effect: CameraEffect, field: str, clock: str) -> str:
    base = getattr(effect.transform, field)
    frames = effect.keyframes
    if not frames or all(getattr(point, field) == base for point in frames):
        return f"{base:.8g}"
    offset = f"({clock}-{effect.start_us})"
    leaves = []
    previous_time, previous = 0, base
    for frame in frames:
        end = frame.offset_us
        value = getattr(frame, field)
        if end == previous_time:
            previous = value
            continue
        if previous == value:
            expr = f"{value:.8g}"
        else:
            ratio = f"(({offset}-{previous_time})/{end - previous_time})"
            ease = _interpolation(frame.easing, ratio)
            expr = f"({previous:.8g}+({value - previous:.8g})*{ease})"
        leaves.append((end, expr))
        previous_time, previous = end, value

    def tree(start: int, end: int) -> str:
        if start == end:
            return leaves[start][1] if start < len(leaves) else f"{previous:.8g}"
        middle = (start + end) // 2
        return f"if(lt({offset},{leaves[middle][0]}),{tree(start, middle)},{tree(middle + 1, end)})"

    return f"if(between({offset},0,{effect.end_us - effect.start_us - 1}),{tree(0, len(leaves))},{base:.8g})"


def camera_filters(
    effect: CameraEffect,
    width: int,
    height: int,
    rate: Fraction,
    source_start_us: int,
    source_aspect: float,
) -> str:
    # All filters consume one frame per output clock tick after the existing fps stage.
    def clock(index: str) -> str:
        return f"({source_start_us}+{index}*{1_000_000 * rate.denominator}/{rate.numerator})"

    if effect.framing == "split":
        # Retain both halves of a two-person recording in separate panes.
        portrait = width < height
        w, h = (width, height // 2) if portrait else (width // 2, height)
        split = "iw/2:ih" if source_aspect >= 1 else "iw:ih/2"
        origin = "iw/2:0" if source_aspect >= 1 else "0:ih/2"
        resize = (
            f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
        )
        stack = "vstack" if portrait else "hstack"
        zoom = value_expression(effect, "zoom", clock("on"))
        fps = f"{rate.numerator}/{rate.denominator}"
        push = (
            ""
            if zoom == "1"
            else f",zoompan=z='{zoom}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d=1:s={width}x{height}:fps={fps}"
        )
        return (
            f"format=yuv444p,split[a][b];[a]crop={split}:0:0,{resize}[first];"
            f"[b]crop={split}:{origin},{resize}[second];[first][second]{stack}{push},format=yuv420p"
        )
    aspect = width / height
    region = effect.region
    filters = ["setsar=1", "format=yuv444p"]
    if region.width != 1 or region.height != 1:
        filters.append(
            f"crop=w='max(2,trunc(iw*{region.width:.9g}))':h='max(2,trunc(ih*{region.height:.9g}))'"
            f":x='iw*{region.x:.9g}':y='ih*{region.y:.9g}':exact=1"
        )
    uniform_fit = effect.framing == "fit"
    if uniform_fit:
        filters.extend(
            (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2",
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2",
            )
        )
    else:
        cx = value_expression(effect, "x", clock("n"))
        cy = value_expression(effect, "y", clock("n"))
        filters.append(
            f"crop=w='min(iw,max(2,trunc(ih*{aspect:.12g})))':"
            f"h='min(ih,max(2,trunc(iw/{aspect:.12g})))':"
            f"x='clip((({cx}-{region.x:.9g})/{region.width:.9g})*iw-ow*{effect.anchor_x:.8g},0,iw-ow)':"
            f"y='clip((({cy}-{region.y:.9g})/{region.height:.9g})*ih-oh*{effect.anchor_y:.8g},0,ih-oh)':exact=1"
        )
    zoom = value_expression(effect, "zoom", clock("on"))
    rotate = bool(
        effect.transform.rotation or any(key.rotation for key in effect.keyframes)
    )
    x = y = "0"
    if zoom != "1":
        cx = value_expression(effect, "x", clock("on"))
        cy = value_expression(effect, "y", clock("on"))
        if uniform_fit:
            x = f"clip(iw*{cx}-iw/zoom*{effect.anchor_x:.8g},0,iw-iw/zoom)"
            y = f"clip(ih*{cy}-ih/zoom*{effect.anchor_y:.8g},0,ih-ih/zoom)"
        else:
            region_aspect = source_aspect * region.width / region.height

            def zoom_origin(center, start, span, anchor, size, ratio):
                # Locate the target inside the first crop, then center the
                # smaller zoom window on it where the source bounds allow.
                target = f"(({center}-{start:.9g})/{span:.9g})*{size}*{ratio:.12g}"
                shift = f"clip(ld(0)-{size}*{anchor:.8g},0,{size}*{ratio - 1:.12g})"
                return (
                    f"st(0,{target});clip(ld(0)-{shift}-{size}/zoom*{anchor:.8g},"
                    f"0,{size}-{size}/zoom)"
                )

            x = zoom_origin(
                cx,
                region.x,
                region.width,
                effect.anchor_x,
                "iw",
                max(1, region_aspect / aspect),
            )
            y = zoom_origin(
                cy,
                region.y,
                region.height,
                effect.anchor_y,
                "ih",
                max(1, aspect / region_aspect),
            )
    fps = f"{rate.numerator}/{rate.denominator}"
    filters.append(
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:s={width}x{height}:fps={fps}"
    )
    if rotate:
        angle = value_expression(effect, "rotation", clock("n"))
        filters.append(f"rotate=a='({angle})*{pi / 180:.12g}':fillcolor=black")
        radians = value_expression(effect, "rotation", clock("on"))
        angle = f"abs({radians}*{pi / 180:.12g})"
        safety = f"if(eq({angle},0),1,(cos({angle})+{max(aspect, 1 / aspect):.10g}*sin({angle}))*1.02)"
        filters.append(
            f"zoompan=z='{safety}':x='(iw-iw/zoom)/2':y='(ih-ih/zoom)/2':d=1:s={width}x{height}:fps={fps}"
        )
    return ",".join((*filters, "setsar=1", "format=yuv420p"))
