import re

from reelio_core.errors import UnsupportedExport
from reelio_core.models import Resolution, TextStyle, word_spans
from reelio_core.typography import TextOccurrence


def ass_escape(text: str) -> str:
    # Break user-provided ASS escape sequences before adding our own.
    return (
        text.replace("\\", "\\\u200b")
        .replace("{", r"\{")
        .replace("}", r"\}")
        .replace("\r\n", "\n")
        .replace("\r", "\n")
        .replace("\n", r"\N")
        .replace("\t", "    ")
    )


def ass_tick(microseconds: int) -> int:
    return (microseconds + 5000) // 10_000


def _timestamp(tick: int) -> str:
    seconds, centiseconds = divmod(tick, 100)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours}:{minutes:02}:{seconds:02}.{centiseconds:02}"


def _bgr(colour: str) -> str:
    return colour[5:7] + colour[3:5] + colour[1:3]


def _colour(colour: str, alpha: int) -> str:
    return f"&H{alpha:02X}{_bgr(colour)}"


def _style(name: str, style: TextStyle, height: int, background: bool = False) -> str:
    alpha = round(255 * (100 - style.opacity) / 100)
    alignment = {"left": 1, "center": 2, "right": 3}[style.alignment]
    size = style.font_size * height / 720
    bold = -1 if style.font_weight == "bold" else 0
    if background and style.background is not None:
        foreground = _colour(style.colour, 255)
        outline = _colour(style.background, alpha)
        border, stroke, shadow = 3, 3 * height / 720, 0
    else:
        foreground = _colour(style.colour, alpha)
        outline = _colour("#000000", alpha)
        border, stroke, shadow = (
            1,
            style.outline * height / 720,
            style.shadow * height / 720,
        )
    return (
        f"Style: {name},{style.font_family},{size:.3f},{foreground},{foreground},{outline},"
        f"{_colour('#000000', alpha)},{bold},0,0,0,100,100,0,0,"
        f"{border},{stroke:.3f},{shadow:.3f},{alignment},8,8,8,1"
    )


def _highlighted(
    cue: TextOccurrence, spans: list[tuple[int, int]], word_indices: tuple[int, ...]
) -> str:
    style = cue.style
    content = []
    cursor = 0
    for index in word_indices:
        start, end = spans[index]
        content.extend(
            (
                ass_escape(cue.text[cursor:start]),
                rf"{{\1c&H{_bgr(style.accent)}&}}",
                ass_escape(cue.text[start:end]),
                rf"{{\1c&H{_bgr(style.colour)}&}}",
            )
        )
        cursor = end
    content.append(ass_escape(cue.text[cursor:]))
    return "".join(content)


def _frames(cue: TextOccurrence) -> list[tuple[int, int, str]]:
    start, end = ass_tick(cue.start_us), ass_tick(cue.end_us)
    plain = ass_escape(cue.text)
    if cue.style.effect == "none":
        return [(start, end, plain)]
    spans = word_spans(cue.text, cue.words)
    terms = {re.sub(r"^\W+|\W+$", "", term.casefold()) for term in cue.style.keywords}
    words = [
        (index, ass_tick(word.start_us), ass_tick(word.end_us))
        for index, word in enumerate(cue.words)
        if not terms or re.sub(r"^\W+|\W+$", "", word.text.casefold()) in terms
    ]
    boundaries = {start, end}
    for _index, first, last in words:
        boundaries.add(first)
        if cue.style.effect == "highlight":
            boundaries.add(last)
    ticks = sorted(boundaries)
    return [
        (
            first,
            last,
            _highlighted(
                cue,
                spans,
                tuple(
                    index
                    for index, left, right in words
                    if left <= first
                    and (cue.style.effect == "karaoke" or first < right)
                ),
            ),
        )
        for first, last in zip(ticks, ticks[1:])
    ]


def _animated(cue, height):
    """One ASS event keeps transforms on the cue's clock across word boundaries."""
    style = cue.style
    duration = min(style.duration_ms, max(1, (cue.end_us - cue.start_us) // 1000))
    spans = (
        word_spans(cue.text, cue.words)
        if cue.words
        else [m.span() for m in re.finditer(r"\S+", cue.text)]
    )
    accents = {a.index: a for a in style.accents}
    terms = {term.casefold().strip(".,!?") for term in style.keywords}
    chunks = []
    cursor = 0
    for i, (left, right) in enumerate(spans):
        word = cue.words[i] if cue.words else None
        at = (word.start_us - cue.start_us) // 1000 if word else 0
        accent = accents.get(i)
        text = cue.text[left:right]
        target = (accent.colour or style.accent) if accent else style.colour
        scale = accent.scale if accent else 100
        blur = (accent.glow if accent else style.glow) * height / 720
        animation = accent.animation if accent else style.animation
        delay = at if accent or style.animation == "reveal" else 0
        length = accent.duration_ms if accent else duration
        end = delay + length
        normal = rf"\fscx{scale}\fscy{scale}"
        colour = rf"\1c&H{_bgr(target)}&"
        tags = rf"\r\blur{blur:.2f}" + normal + colour
        if accent and word and at > 0:
            tags = rf"\r\t({at - 1},{at},{colour}\blur{blur:.2f}{normal})"
        if animation == "pop":
            tags += (
                rf"\t({max(0, delay - 1)},{delay},\fscx{scale * 0.72:.2f}\fscy{scale * 0.72:.2f})"
                if delay
                else r"\fscx72\fscy72"
            )
            tags += rf"\t({delay},{end},{normal})"
        if animation in ("fade", "reveal") or (style.animation == "reveal" and accent):
            tags += rf"\alpha&HFF&\t({delay},{end},\alpha&H{round(255 * (100 - style.opacity) / 100):02X}&)"
        if accent and animation == "slide":
            tags += rf"\fsp{height / 160:.2f}\t({delay},{end},\fsp0)"
        if (
            not accent
            and word
            and style.effect != "none"
            and (not terms or text.casefold().strip(".,!?") in terms)
        ):
            tags += (
                rf"\t({max(0, at - 1)},{at},\1c&H{_bgr(style.accent)}&)"
                if at
                else rf"\1c&H{_bgr(style.accent)}&"
            )
            if style.effect == "highlight":
                finish = (word.end_us - cue.start_us) // 1000
                tags += rf"\t({finish},{finish + 1},{colour})"
        chunks.extend(
            (ass_escape(cue.text[cursor:left]), "{" + tags + "}", ass_escape(text))
        )
        cursor = right
    chunks.append(ass_escape(cue.text[cursor:]))
    return [(ass_tick(cue.start_us), ass_tick(cue.end_us), "".join(chunks))]


def build_ass(cues: tuple[TextOccurrence, ...], resolution: Resolution) -> str:
    width, height = resolution.width, resolution.height
    styles: dict[TextStyle, str] = {}
    headers = []
    events = []
    for layer, cue in enumerate(cues):
        style = cue.style
        if style not in styles:
            name = f"S{len(styles)}"
            styles[style] = name
            headers.append(_style(name, style, height))
            if style.background is not None:
                headers.append(_style(name + "B", style, height, background=True))
        name = styles[style]
        x, y = round(width * style.x / 100), round(height * style.y / 100)
        position = rf"{{\pos({x},{y})}}"

        if style.animation == "slide":
            position = rf"{{\move({x},{y + round(height * 0.045)},{x},{y},0,{style.duration_ms})}}"

        def dialogue(
            event_layer: int, first: int, last: int, style_name: str, text: str
        ) -> str:
            return (
                f"Dialogue: {event_layer},{_timestamp(first)},{_timestamp(last)},"
                f"{style_name},,0,0,0,,{position}{text}"
            )

        if style.background is not None:
            events.append(
                dialogue(
                    layer * 2,
                    ass_tick(cue.start_us),
                    ass_tick(cue.end_us),
                    name + "B",
                    ass_escape(cue.text),
                )
            )
        frames = (
            _animated(cue, height)
            if style.animation != "none" or style.glow or style.accents
            else _frames(cue)
        )
        for first, last, text in frames:
            if last > first:
                events.append(dialogue(layer * 2 + 1, first, last, name, text))
        if len(events) > 50_000:
            raise UnsupportedExport(
                "The styled subtitle event count exceeds the export limit."
            )

    return "\n".join(
        [
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {width}",
            f"PlayResY: {height}",
            "WrapStyle: 0",
            "ScaledBorderAndShadow: yes",
            "[V4+ Styles]",
            "Format: Name,Fontname,Fontsize,PrimaryColour,SecondaryColour,OutlineColour,BackColour,"
            "Bold,Italic,Underline,StrikeOut,ScaleX,ScaleY,Spacing,Angle,BorderStyle,Outline,"
            "Shadow,Alignment,MarginL,MarginR,MarginV,Encoding",
            *headers,
            "[Events]",
            "Format: Layer,Start,End,Style,Name,MarginL,MarginR,MarginV,Effect,Text",
            *events,
            "",
        ]
    )
