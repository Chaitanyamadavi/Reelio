"""Pure production decisions. Agents receive data, never a store, client or worker."""

import re
from uuid import UUID, uuid5

from reelio_core.audio_models import Enhancement
from reelio_core.cut import AddClip, DeleteClip
from reelio_core.errors import InvalidEdit
from reelio_core.models import TextElement, TextStyle
from reelio_director.models import CreativeBrief, Format, Report
from reelio_director.plans import (
    BriefTreatment,
    Cut,
    EditAction,
    Plan,
    RenderAction,
    Stage,
    Text,
)
from reelio_gateway.models import Brief, Recommendation, ScriptAdvice

from .models import Analysis
from .production import (
    Assembly,
    Beat,
    Composition,
    Cue,
    Evidence,
    Production,
    ProjectContext,
    Publication,
    Screenplay,
    Shot,
    Sound,
)

Advice = Brief | Recommendation | None


def planning(
    project_id: UUID,
    revision: int,
    spec: Production,
    output: Format,
    available: int,
    pace: str,
    replaced_clip: UUID | None,
) -> ProjectContext:
    text = spec.instruction
    title = re.search(
        r"""(?:titled?|called|named)\s*[:=]?\s*["“']([^"”'\n]{1,100})["”']""",
        text,
        re.I,
    )
    runtime = re.search(
        r"\b(\d+(?:\.\d+)?)\s*[- ]?\s*(s|seconds?|secs?|minutes?|mins?)\b", text, re.I
    )
    target = min(available, 20_000_000)
    if runtime:
        unit = 60 if runtime[2].lower().startswith("m") else 1
        seconds = float(runtime[1]) * unit
        if not 0.5 <= seconds <= 900:
            raise InvalidEdit("Request between half a second and 15 minutes.")
        target = round(seconds * 1e6)
    if target > available or target < 500_000:
        raise InvalidEdit(
            "Choose enough footage for the requested runtime (minimum 0.5 seconds)."
        )
    if re.search(r"\b(fast|quick|energetic)\b", text, re.I):
        pace = "quick"
    elif re.search(r"\b(slow|measured|calm)\b", text, re.I):
        pace = "measured"
    return ProjectContext(
        project_id=project_id,
        revision=revision,
        available_us=available,
        replaced_clip=replaced_clip,
        title=title[1].strip() if title else None,
        brief=CreativeBrief(
            objective=text,
            sources=spec.sources,
            duration_us=target,
            pace=pace,
            format=output,
        ),
    )


def media(context: ProjectContext, analyses: list[Analysis], strategy: str) -> Evidence:
    cues = []
    if tuple(item.source.asset_id for item in analyses) != context.brief.sources:
        raise InvalidEdit("Analysis does not match the approved source order.")
    for item in analyses:
        source = item.source
        anchor = {
            "activity": item.activity_us or 0,
            "opening": 0,
            "middle": source.duration_us // 2,
        }[strategy]
        cues.append(
            Cue(
                asset_id=source.asset_id,
                duration_us=source.duration_us,
                anchor_us=anchor,
                has_audio=source.has_audio,
                exposure=item.exposure,
            )
        )
    return Evidence(cues=tuple(cues))


def story(
    context: ProjectContext, evidence: Evidence, order: str, advice: Advice
) -> Screenplay:
    cues = list(evidence.cues)
    if order == "reverse" or re.search(
        r"\breverse order\b", context.brief.objective, re.I
    ):
        cues.reverse()
    notes = advice.beats if isinstance(advice, ScriptAdvice) else []
    if notes and len(notes) != len(cues):
        raise InvalidEdit("The screenplay must supply one beat per source.")
    weights = [note.weight for note in notes] if notes else [1] * len(cues)
    # Allocate capped shares first and redistribute their unused time.
    remaining = context.brief.duration_us
    total = sum(weights)
    lengths = {}
    for cue, weight in sorted(
        zip(cues, weights, strict=True), key=lambda pair: pair[0].duration_us / pair[1]
    ):
        length = min(remaining * weight // total, cue.duration_us)
        lengths[cue.asset_id] = length
        remaining -= length
        total -= weight
    synopsis = advice.summary if advice else context.brief.objective
    title = context.title
    if (
        not title
        and advice
        and re.search(
            r"\b(add|create|suggest) (?:a )?title\b", context.brief.objective, re.I
        )
    ):
        title = advice.title if isinstance(advice, Brief) else advice.headline
    beats = []
    sentences = re.split(r"(?<=[.!?])\s+", synopsis)
    for i, cue in enumerate(cues):
        purpose = (
            "Opening"
            if i == 0
            else "Resolution"
            if i == len(cues) - 1
            else "Development"
        )
        beats.append(
            Beat(
                cue=cue,
                purpose=notes[i].purpose
                if notes
                else f"{purpose} · {sentences[min(i, len(sentences) - 1)][:120]}",
                line=notes[i].line if notes else "",
                duration_us=lengths[cue.asset_id],
            )
        )
    return Screenplay(synopsis=synopsis, title=title, beats=tuple(beats))


def editing(context: ProjectContext, script: Screenplay, technique: str) -> Assembly:
    shots = []
    for beat in script.beats:
        cue, duration = beat.cue, beat.duration_us
        start = min(cue.anchor_us, cue.duration_us - duration)
        if (
            (technique == "montage" or context.brief.pace == "quick")
            and duration >= 1_000_000
            and start + duration + 200_000 <= cue.duration_us
        ):
            split = duration // 2
            shots.append(
                Shot(asset_id=cue.asset_id, start_us=start, end_us=start + split)
            )
            duration -= split
            start = cue.duration_us - duration
        shots.append(
            Shot(asset_id=cue.asset_id, start_us=start, end_us=start + duration)
        )
    return Assembly(shots=tuple(shots))


def audio(context: ProjectContext, evidence: Evidence, treatment: str) -> Sound:
    audible = sum(c.has_audio for c in evidence.cues)
    text = context.brief.objective.lower()
    if "clear speech" in text or "speech focus" in text:
        treatment = "speech"
    elif "normalize" in text or "clear audio" in text:
        treatment = "normalize"
    if "original audio" in text or not audible:
        treatment = "original"
    return Sound(
        enhancement=Enhancement(
            normalize=treatment != "original",
            compress=treatment == "speech",
            speech_focus=treatment == "speech",
        ),
        audible_sources=audible,
    )


def visual(context: ProjectContext, script: Screenplay, preset: str) -> Composition:
    for name in ("cinematic", "natural", "soft-portrait", "clean-product"):
        if name.replace("-", " ") in context.brief.objective.lower():
            preset = name
            break
    height = context.brief.format.resolution.height
    return Composition(
        preset=preset, title=script.title, title_size=min(120, max(12, height // 9))
    )


def quality(
    context: ProjectContext,
    assembly: Assembly,
    sound: Sound,
    composition: Composition,
    policy: str,
    limit: int,
    token: UUID,
) -> tuple[Plan, tuple[str, ...]]:
    brief = context.brief.model_copy(
        update={"visuals": composition.preset, "audio": sound.enhancement}
    )
    operations = [
        Cut(
            edit=AddClip(
                asset_id=shot.asset_id,
                clip_id=uuid5(token, f"shot-{i}"),
                source_start_us=shot.start_us,
                source_end_us=shot.end_us,
            )
        )
        for i, shot in enumerate(assembly.shots)
    ]
    if context.replaced_clip:
        operations.insert(0, Cut(edit=DeleteClip(clip_id=context.replaced_clip)))
    operations.append(BriefTreatment())
    changes = []
    if title := composition.title:
        # Conservative layout estimate for bold titles. Recheck after each correction.
        width = brief.format.resolution.width * (
            0.7 if policy == "extra-title-margin" else 0.85
        )
        size = composition.title_size
        span = min(1_500_000, brief.duration_us)
        readable = min(brief.duration_us, max(1_000_000, len(title) * 80_000))
        while True:
            if len(title) * size * 0.75 > width:
                new_size = int(width / (len(title) * 0.75))
                if new_size < 8:
                    raise InvalidEdit("Shorten the title to fit this output size.")
                change = (
                    f"Reduced title from {size} to {new_size} px for the safe area."
                )
                size = new_size
            elif span < readable:
                change = (
                    f"Extended title from {span} to {readable} µs for reading time."
                )
                span = readable
            else:
                break
            if len(changes) >= limit:
                raise InvalidEdit(
                    "Title refinement budget exhausted. Shorten the title or allow another pass."
                )
            changes.append(change)
        operations.append(
            Text(
                element=TextElement(
                    id=uuid5(token, "title"),
                    text=title,
                    start_us=0,
                    end_us=span,
                    style=TextStyle(font_size=size, font_weight="bold", y=70),
                )
            )
        )
    edit = Stage(
        id=uuid5(token, "apply"),
        title="Apply approved assembly",
        approval=True,
        action=EditAction(operations=tuple(operations)),
    )
    preview = Stage(
        id=uuid5(token, "preview"),
        title="Preview and inspect",
        depends_on=(edit.id,),
        action=RenderAction(kind="preview"),
    )
    final = Stage(
        id=uuid5(token, "final"),
        title="Export MP4",
        approval=True,
        depends_on=(preview.id,),
        action=RenderAction(kind="export"),
    )
    return Plan(
        id=token,
        project_id=context.project_id,
        target_revision=context.revision,
        brief=brief,
        stages=(edit, preview, final),
    ), tuple(changes)


def publishing(
    context: ProjectContext,
    script: Screenplay,
    report: Report,
    style: str,
    advice: Advice,
) -> Publication:
    headline = (
        advice.title
        if isinstance(advice, Brief)
        else advice.headline
        if advice
        else None
    )
    duration = report.duration_us / 1e6
    title = script.title or headline or f"{duration:g}-second highlight"
    # Keep private production instructions out of the default publishing copy.
    count = len(script.beats)
    description = (
        advice.summary
        if advice
        else (
            f"{title} · {duration:g} seconds · {context.brief.format.aspect} · "
            f"{count} {'scene' if count == 1 else 'scenes'} · {context.brief.pace} pace"
        )
    )
    return Publication(
        title=title,
        description=description[:200] if style == "concise" else description,
        resolution=context.brief.format.resolution,
        duration_us=report.duration_us,
        revision=report.revision,
        preview_id=report.id,
        warnings=tuple(f.message for f in report.findings if f.level == "warning"),
    )
