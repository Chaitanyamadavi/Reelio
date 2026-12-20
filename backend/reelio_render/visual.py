from fractions import Fraction
from pathlib import Path

from reelio_core.visual import parse_cube
from reelio_core.visual_models import ColorControls, Grade, VisualEffect

from .errors import RenderFailed


def grade_filters(controls: ColorControls) -> list[str]:
    c = controls
    filters = []
    if c.black or c.white:
        # Positive black raises the input black point. Positive white lowers the input white point.
        black = max(c.black, 0) * 0.12
        white = 1 - max(c.white, 0) * 0.12
        lift = max(-c.black, 0) * 0.12
        peak = 1 + min(c.white, 0) * 0.12
        levels = [
            f"{channel}imin={black:.5g}:{channel}imax={white:.5g}:"
            f"{channel}omin={lift:.5g}:{channel}omax={peak:.5g}"
            for channel in "rgb"
        ]
        filters.append("colorlevels=" + ":".join(levels))
    if c.exposure:
        gain = 2 ** (c.exposure * 0.55)
        # A bounded shoulder preserves the ends of the display-referred range.
        curve = f"val*{gain:.8g}/(1+({gain:.8g}-1)*val/maxval)"
        filters.append(
            "lutrgb=" + ":".join(f"{channel}='{curve}'" for channel in "rgb")
        )
    if c.brightness or c.contrast or c.saturation or c.gamma:
        brightness = c.brightness * 0.19
        filters.append(
            f"eq=brightness={brightness:.7g}:contrast={1 + c.contrast * 0.48:.7g}:"
            f"saturation={1 + c.saturation:.7g}:gamma={2 ** (c.gamma * 0.65):.7g}"
        )
    if (
        c.temperature
        or c.tint
        or c.red
        or c.green
        or c.blue
        or c.shadows
        or c.highlights
    ):
        channels = (
            c.red * 0.10 + c.temperature * 0.095,
            c.green * 0.10 + c.tint * 0.085,
            c.blue * 0.10 - c.temperature * 0.095,
        )
        balance = [
            f"{channel}{tone}={value + lift:.7g}"
            for tone, lift in (
                ("s", c.shadows * 0.16),
                ("m", 0),
                ("h", c.highlights * 0.16),
            )
            for channel, value in zip("rgb", channels, strict=True)
        ]
        filters.append(
            "colorbalance="
            + ":".join(balance)
            + f":pl={int(not (c.highlights or c.shadows))}"
        )
    if c.sharpening:
        filters.append(f"unsharp=5:5:{c.sharpening * 1.15:.7g}")
    return filters


def resolve_grade(grade: Grade, lut_directory: Path | None, work: Path) -> list[str]:
    filters = grade_filters(grade.controls)
    if grade.lut and grade.lut_intensity:
        if lut_directory is None:
            raise RenderFailed("The imported LUT directory is unavailable.")
        source = lut_directory / f"{grade.lut}.cube"
        if source.is_symlink() or not source.is_file():
            raise RenderFailed("Import the referenced LUT again before exporting.")
        lut = parse_cube(source.read_bytes())
        if lut.digest != grade.lut:
            raise RenderFailed("An imported LUT failed its integrity check.")
        name = f"lut-{grade.lut}-{grade.lut_intensity:g}.cube"
        target = work / name
        if not target.exists():
            target.write_bytes(lut.serialize(grade.lut_intensity))
        filters.append(f"lut3d=file={name}:interp=tetrahedral")
    return filters


def effect_filters(effect: VisualEffect, width: int, height: int) -> str:
    i = effect.intensity if not effect.keyframes else 1
    match effect.kind:
        case "vignette":
            return f"vignette=angle={i * 0.85:.6g}:eval=init:dither=0"
        case "film-grain":
            return f"noise=alls={max(1, round(i * 35))}:allf=t+u:all_seed=8201"
        case "blur" | "background-blur":
            return f"gblur=sigma={max(0.01, i * 16):.7g}:steps=2"
        case "glow":
            return f"gblur=sigma={i * 6:.7g},eq=brightness={i * 0.13:.7g}:gamma={1 + i * 0.3:.7g}"
        case "diffusion":
            return f"gblur=sigma={i * 2.4:.7g},eq=contrast={1 - i * 0.17:.7g}:gamma={1 + i * 0.16:.7g}"
        case "tint":
            return f"colorize=hue={_hue(effect.color):.7g}:saturation={i * 0.75:.7g}:lightness=0.5:mix={i * 0.42:.7g}"
        case "desaturate":
            return f"hue=s={1 - i:.7g}"
        case "pixelate":
            w = max(4, width // round(1 + i * 32))
            h = max(4, height // round(1 + i * 32))
            return f"scale={w}:{h}:flags=area,scale={width}:{height}:flags=neighbor"
        case "letterbox":
            band = round(height * i * 0.14)
            return f"drawbox=x=0:y=0:w=iw:h={band}:color=black:t=fill,drawbox=x=0:y=ih-{band}:w=iw:h={band}:color=black:t=fill"


def _hue(color: str) -> float:
    from colorsys import rgb_to_hsv

    return 360 * rgb_to_hsv(*(int(color[i : i + 2], 16) / 255 for i in (1, 3, 5)))[0]


def weight(
    effect: VisualEffect,
    clock: str,
) -> str:
    offset = f"({clock}-{effect.start_us})"
    points = [
        (0, effect.intensity),
        *((item.offset_us, item.intensity) for item in effect.keyframes),
    ]
    result = f"{points[-1][1] if effect.keyframes else 1:.7g}"
    for (start, low), (end, high) in reversed(list(zip(points, points[1:]))):
        if start != end:
            result = f"if(lt({offset},{end}),{low:.7g}+({high - low:.7g})*({offset}-{start})/{end - start},{result})"
    return f"if(gte({offset},0)*lt({clock},{effect.end_us}),{result},0)"


def add_effect(
    graph: list[str],
    source: str,
    output: str,
    effect: VisualEffect,
    width: int,
    height: int,
    rate: Fraction,
    start_us: int,
    end_us: int,
) -> None:
    filters = effect_filters(effect, width, height)
    # Preserve the original detail for diffusion and glow with a bounded blend.
    base_strength = 0.38 if effect.kind in ("diffusion", "glow") else 1
    if (
        not effect.keyframes
        and effect.start_us <= start_us
        and effect.end_us >= end_us
        and base_strength == 1
    ):
        graph.append(f"[{source}]{filters},format=yuv420p[{output}]")
        return
    clock = f"({start_us}+(N-1)*{1_000_000 * rate.denominator}/{rate.numerator})"
    amount = weight(effect, clock)
    if base_strength < 1:
        amount = f"({amount})*{base_strength}"
    graph.extend(
        (
            f"[{source}]split[{output}dry][{output}wet]",
            f"[{output}wet]{filters},format=yuv420p[{output}filtered]",
            f"[{output}dry][{output}filtered]blend=all_expr='A+(B-A)*({amount})'[{output}]",
        )
    )


def clip_visual_filters(
    plan,
    segment,
    normalized,
    grade_dir,
    work,
    mask_path,
    media_path,
    input_count,
):
    # Imports stay on the visual path and do not affect legacy renders.
    from reelio_core.probe import IMAGE_FORMATS

    settings = plan.visual
    width, height = plan.resolution.width, plan.resolution.height
    rate = plan.rate
    clock_start = segment.source_start_us
    clock_end = clock_start + segment.source_duration_us
    grades = [
        grade
        for grade in settings.grades
        if grade.clip_id is None or grade.clip_id == segment.clip_id
    ]
    grades.sort(key=lambda grade: grade.clip_id is not None)
    controls = [
        item for grade in grades for item in resolve_grade(grade, grade_dir, work)
    ]
    filters = [
        f"[0:V:0]{normalized}{',' if controls else ''}{','.join(controls)},format=yuv420p[visualbase]"
    ]
    picture = "visualbase"
    inputs = []
    effects = sorted(
        (
            effect
            for effect in settings.effects
            if effect.clip_id == segment.clip_id
            and effect.end_us > clock_start
            and effect.start_us < clock_end
            and (effect.intensity or effect.keyframes)
        ),
        key=lambda effect: effect.layer,
    )
    mask = next(
        (item for item in settings.masks if item.clip_id == segment.clip_id), None
    )
    background = any(item.kind == "background-blur" for item in effects) or (
        mask and (mask.background_color or mask.background_asset_id)
    )
    for index, effect in enumerate(
        item for item in effects if item.kind != "background-blur"
    ):
        output = f"effect{index}"
        add_effect(
            filters,
            picture,
            output,
            effect,
            width,
            height,
            rate,
            clock_start,
            clock_end,
        )
        picture = output
    if background:
        inputs.extend(("-threads", "1", "-i", str(mask_path)))
        rgba_original = "subjectsource"
        filters.append(f"[{picture}]split[backgroundbase][{rgba_original}]")
        picture = "backgroundbase"
        if mask.background_asset_id or mask.background_color:
            if mask.background_asset_id:
                inputs.extend(
                    (
                        "-protocol_whitelist",
                        "file",
                        "-format_whitelist",
                        ",".join(sorted(IMAGE_FORMATS)),
                        "-threads",
                        "1",
                        "-i",
                        str(media_path(mask.background_asset_id)),
                    )
                )
            else:
                inputs.extend(
                    (
                        "-f",
                        "lavfi",
                        "-i",
                        f"color=c=0x{mask.background_color[1:]}:s={width}x{height}:r={rate}",
                    )
                )
            fit = (
                f"scale={width}:{height}:force_original_aspect_ratio=increase,"
                f"crop={width}:{height},setsar=1,format=yuv420p"
            )
            filters.append(f"[{input_count + 1}:v]{fit}[replacement]")
            filters.append(
                f"[{picture}][replacement]overlay=shortest=0:repeatlast=1[filledbackground]"
            )
            picture = "filledbackground"
        for index, effect in enumerate(
            item for item in effects if item.kind == "background-blur"
        ):
            output = f"backeffect{index}"
            add_effect(
                filters,
                picture,
                output,
                effect,
                width,
                height,
                rate,
                clock_start,
                clock_end,
            )
            picture = output
        restore_subject(
            filters, picture, rgba_original, f"{input_count}:v", "maskedclip"
        )
        picture = "maskedclip"
    return inputs, filters, picture


def restore_subject(graph, background, original, mask, result):
    graph.extend(
        (
            f"[{original}]format=yuva420p[{result}original]",
            f"[{mask}]format=gray[{result}alpha]",
            f"[{result}original][{result}alpha]alphamerge[{result}subject]",
            f"[{background}][{result}subject]overlay=eof_action=pass:format=yuv420[{result}]",
        )
    )


def render_clip_mask(
    plan,
    segment,
    config,
    media_path,
    target: Path,
    cache,
    executable,
    deadline,
    progress,
):
    from .camera import camera_filters
    from .control import render_control
    from .ffmpeg import _run
    from .segmentation import prepare_mask

    width, height = plan.resolution.width, plan.resolution.height
    rate = f"{plan.rate.numerator}/{plan.rate.denominator}"
    control = render_control.get()
    mode = control.mode if control else "eco"
    base = ["-filter_threads", "1"]
    if config:
        samples = prepare_mask(
            config,
            segment.asset,
            media_path(segment.asset.id),
            target.parent,
            cache,
            segment.source_start_us,
            segment.source_start_us + segment.source_duration_us,
            mode,
            executable,
            progress,
        )
        # Preserve the source's sample geometry until the camera transform is applied.
        base += [
            "-f",
            "rawvideo",
            "-pix_fmt",
            "gray",
            "-video_size",
            f"{samples.width}x{samples.height}",
            "-framerate",
            f"1000000/{samples.interval_us}",
            "-i",
            str(samples.path),
        ]
        if plan.background:
            from .background import geometry

            w, h, x, y = geometry(
                plan.background, segment.asset.resolution, width, height
            )
            framing = (
                f"scale={w}:{h},pad={width}:{height}:{x}:{y}:color=black,format=gray"
            )
        elif segment.camera:
            resolution = segment.asset.resolution
            framing = camera_filters(
                segment.camera,
                width,
                height,
                plan.rate,
                segment.source_start_us,
                resolution.width / resolution.height,
            )
            framing += ",scale=in_range=limited:out_range=full,format=gray"
        else:
            framing = (
                f"scale={width}:{height}:force_original_aspect_ratio=decrease:force_divisible_by=2,"
                f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=black,format=gray"
            )
        # Extend the final sampled mask before rate conversion to use the right
        # source frame grid. Nearest timestamp sampling is followed by smoothing.
        filters = f"tpad=stop_mode=clone:stop=2,fps=fps={rate}:start_time=0,{framing}"
    else:
        base += ["-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:r={rate}"]
        filters = "scale=in_range=limited:out_range=full,format=gray"
    script = target.with_suffix(".filters")
    script.write_text(filters, encoding="ascii")
    _run(
        executable,
        [
            *base,
            "-map",
            "0:v:0",
            "-filter_script:v",
            str(script),
            "-frames:v",
            str(segment.frames),
            "-c:v",
            "ffv1",
            "-pix_fmt",
            "gray",
            "-threads",
            "1",
            str(target),
        ],
        deadline,
        watch=target.parent,
    )
