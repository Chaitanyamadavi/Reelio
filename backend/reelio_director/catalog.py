from reelio_core.schema import SchemaV1

from .models import Workflow
from .plans import Recipe

CATALOG: dict[Workflow, tuple] = {
    "podcast-shorts": (
        "Podcast Shorts Production",
        "Rank highlights and produce editable vertical projects.",
        ("source recordings", "target duration"),
        (
            "provided transcript or local speech",
            "style profile",
            "preview or batch export",
        ),
        ("podcast", "interview"),
        ("cut", "typography", "camera", "audio", "clipping"),
        "One local analysis and optional sequential renders.",
        "Ranked candidates, editable child projects and optional exports.",
        "Ranking and framing use heuristics. Local speech requires a cached model or use supplied timed cues.",
        "Use timed audio or video and select a supported portrait format. Required ranges must fit ranked candidates.",
    ),
    "reference-guided": (
        "Reference-Guided Editing",
        "Apply a reusable style profile and produce a technical comparison.",
        ("source footage", "style profile"),
        ("local reference analysis", "transcript", "music"),
        ("general", "talking-head", "product"),
        ("cut", "typography", "motion", "audio", "camera", "visual", "scene"),
        "Reference analysis samples up to 120 seconds. Rendering uses the shared queue.",
        "Editing plan, profile compatibility and inspected previews.",
        "Sampling estimates cadence, visual movement and colour. Reference media never become an asset of the edit automatically.",
        "Create the profile from an authorized reference or select a saved profile. Source and reference roles are distinct.",
    ),
    "website-product-launch": (
        "Website Product Launch",
        "Build and animate a product storyboard from an approved capture.",
        ("approved imported capture", "product objective"),
        ("storyboard", "brand", "music", "sound effects"),
        ("product",),
        ("scene", "motion", "typography", "audio"),
        "One shared render job. Website capture is a separate user-approved task.",
        "Editable product scenes plus optional preview and export.",
        "Uses supplied local assets and authored storyboard text.",
        "Choose a previously approved capture or imported screenshot and match the storyboard aspect to the brief.",
    ),
    "branded-content": (
        "Branded Content Production",
        "Arrange approved images and video with a reusable brand definition.",
        ("creative brief",),
        ("brand", "storyboard", "music", "style profile"),
        ("product", "general"),
        ("scene", "typography", "motion", "audio", "visual"),
        "One shared render job.",
        "Editable branded storyboard scenes.",
        "Brand compliance is reviewed by the user.",
        "Only use brand assets belonging to this project.",
    ),
    "talking-head": (
        "Talking-Head Enhancement",
        "Structure clips, align captions and treat dialogue and framing.",
        ("source video",),
        ("saved transcript", "camera treatment", "audio enhancement", "visual preset"),
        ("talking-head", "interview", "education"),
        ("cut", "typography", "audio", "camera", "visual"),
        "Lightweight edit planning. Transcription and tracking may be prepared separately.",
        "One undoable timeline edit and optional preview.",
        "Stable framing uses an authored transform. Subject trajectories can be prepared with the Camera Engine.",
        "Use a transcript matching the selected source. Excluded moments must be outside the placed clips.",
    ),
    "animated-explainer": (
        "Animated Explainer",
        "Produce an editable sequence of template-based explanations.",
        ("creative brief",),
        ("storyboard", "brand", "music", "style profile"),
        ("education", "product"),
        ("scene", "motion", "typography", "audio"),
        "One shared render job with a mode-specific worker budget.",
        "Editable scenes, optional preview and final export.",
        "Uses existing templates, media and graphics.",
        "Scene assets must be imported sources and scene bounds must match the canvas.",
    ),
    "prompt-to-scene": (
        "Prompt to Scene",
        "Build an editable composition from an agent-authored scene or storyboard.",
        ("structured scene or storyboard",),
        ("brand", "music"),
        ("education", "product", "general"),
        ("scene", "motion", "typography", "audio"),
        "Shared rendering and template budgets apply.",
        "Editable composition and inspected output.",
        "Scene authoring uses the existing layer and template system.",
        "Supply validated scene parameters within the project aspect and layer budgets.",
    ),
}


class SkillSummary(SchemaV1):
    id: Workflow
    name: str
    description: str


class SkillRequirements(SkillSummary):
    required: tuple[str, ...]
    optional: tuple[str, ...]
    content_types: tuple[str, ...]
    engines: tuple[str, ...]
    resource_requirements: str
    outputs: str
    limitations: str
    validation_rules: str
    parameters: dict[str, dict]


def summary():
    return tuple(
        SkillSummary(id=key, name=item[0], description=item[1])
        for key, item in CATALOG.items()
    )


def requirements(skill):
    (
        name,
        description,
        required,
        optional,
        content,
        engines,
        resources,
        outputs,
        limitations,
        validation,
    ) = CATALOG[skill]
    fields = [
        "workflow",
        "mode",
        "preview",
        "export",
        "approvals",
        "profile_id",
        "title",
    ]
    if skill == "podcast-shorts":
        fields.extend(("speech", "shorts_count"))
    else:
        fields.extend(("music_id", "sound_effects"))
    if skill in {"reference-guided", "talking-head"}:
        fields.append("transcript_id")
    schema = Recipe.model_json_schema()
    parameters = {key: schema["properties"][key] for key in fields}
    if skill in {
        "website-product-launch",
        "branded-content",
        "animated-explainer",
        "prompt-to-scene",
    }:
        parameters["storyboard"] = {
            "type": "object",
            "description": "Storyboard object from the editing-plan tool schema.",
        }
        parameters["scene"] = {
            "type": "object",
            "description": "One existing Scene edit, as defined in the editing-plan tool schema.",
        }
    return SkillRequirements(
        id=skill,
        name=name,
        description=description,
        required=required,
        optional=optional,
        content_types=content,
        engines=engines,
        resource_requirements=resources,
        outputs=outputs,
        limitations=limitations,
        validation_rules=validation,
        parameters=parameters,
    )
