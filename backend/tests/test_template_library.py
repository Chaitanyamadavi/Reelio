"""Local reference evidence, portable recipes and atomic video-backed versions."""

import subprocess
from uuid import uuid4

import numpy as np
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from reelio_api.main import app
from reelio_api.template_library import LIBRARY
from reelio_clipping.advanced import shot_boundaries
from reelio_clipping.learning import PictureEvidence, TechniqueTemplate
from reelio_clipping.library import Library, SaveTemplate, compatibility
from reelio_clipping.models import Signal
from reelio_core.errors import EditConflict, InvalidEdit
from reelio_core.models import ProjectSettings
from reelio_core.recipe import EditRecipe
from reelio_core.store import ProjectStore
from reelio_render.errors import RenderFailed


@pytest.mark.parametrize(
    "invalid",
    [
        {"schema_version": 2},
        {"recipe": {"schema_version": False}},
        {"recipe": {"shot_interval_ms": -1}},
        {"recipe": {"caption": {"y": 101}}},
        {"recipe": {"effect": "custom shader"}},
        {"recipe": {"music_id": str(uuid4())}},
        {"recipe": {"origin": {"id": str(uuid4()), "name": "Local", "version": 1}}},
        {"media": "movie.mp4"},
        {"recipe": {"caption": {"text": "copied"}}},
        {"name": "  "},
    ],
)
def test_portable_file_is_strict_and_media_free(invalid):
    with pytest.raises(ValidationError):
        TechniqueTemplate.model_validate({"name": "Shorts", "recipe": {}, **invalid})


def test_reference_analysis_is_disposable_and_measures_known_timing(tmp_path, ffprobe):
    path = tmp_path / "reference.mp4"
    # White strokes on a shared baseline simulate outlined glyphs independent of OS fonts.
    text = ",".join(
        f"drawbox=x={x}:y=125:w=5:h=14:color=white:t=fill" for x in range(100, 220, 10)
    )
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=red:s=320x180:r=24:d=8",
            "-f",
            "lavfi",
            "-i",
            r"aevalsrc=0.55*sin(2*PI*250*t)*lt(mod(t\,0.5)\,0.06):s=48000:d=8",
            "-vf",
            "drawbox=color=blue:t=fill:enable='between(t,2,3.999)+gte(t,6)'," + text,
            "-threads",
            "1",
            "-c:v",
            "libx264",
            "-c:a",
            "aac",
            path,
        ],
        check=True,
    )
    with TestClient(app, base_url="http://127.0.0.1") as api:
        args = dict(
            content=path.read_bytes(),
            headers={"Content-Type": "application/octet-stream"},
        )
        url = LIBRARY + "/analyze?filename=reference.mp4&category=Gaming"
        result = api.post(url, **args).raise_for_status().json()
        assert result["sampled_us"] == 8_000_000 and result["frames"] == 48
        assert len(result["observations"]) == 9
        assert all(
            0 <= x["confidence"] <= 1 and x["limitation"]
            for x in result["observations"]
        )
        draft = result["template"]
        recipe = draft["recipe"]
        assert recipe["shot_interval_ms"] == 2000 and recipe["beat_sync"]
        assert 70 <= recipe["caption"]["y"] <= 76
        assert draft["category"] == "Gaming" and "reference.mp4" not in str(draft)
        assert api.post(LIBRARY + "/check", json=draft).json() == draft
        assert (
            api.post(
                LIBRARY + "/check", json={**draft, "schema_version": 2}
            ).status_code
            == 422
        )
        assert api.post(url + "&start_us=9000000", **args).is_error
        assert api.get("/api/projects").json() == [] and api.get(LIBRARY).json() == []


def test_unstable_texture_is_not_text():
    evidence = PictureEvidence()
    for row in [10, 35, 26, 13, 48, 36, 40, 14, 45, 60]:
        frame = np.zeros((72, 128, 3), dtype=np.uint8)
        frame[row : row + 5, 32:96:5] = 255
        evidence(frame.tobytes(), 128, 72)
    assert evidence.captions and evidence.caption()[0] is None


def test_pacing_follows_the_target():
    scene = Signal(start_us=2_250_000, end_us=3_000_000, cuts=1)
    assert shot_boundaries(
        0, 6_000_000, [scene], EditRecipe(shot_interval_ms=2000)
    ) == [2_250_000, 4_250_000]


def test_persistent_versions_preview_and_failure_recovery(
    tmp_path, ffprobe, monkeypatch
):
    store = ProjectStore(tmp_path / "store", ffprobe)
    library = Library(store)
    template = TechniqueTemplate(
        name="Local",
        recipe=EditRecipe(
            intensity="minimal",
            background="blur",
            caption={"y": 65},
            effect="vignette",
            shot_interval_ms=2200,
        ),
    )
    first = library.save(SaveTemplate(template=template))
    path = library.root / str(first.id) / "1" / "preview.mp4"
    pixels = subprocess.check_output(
        [
            "ffmpeg",
            "-v",
            "error",
            "-i",
            path,
            "-vf",
            "fps=1,scale=32:48",
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )
    assert len(pixels) == 6 * 32 * 48 and pixels[:1536] != pixels[-1536:]
    parent = store.create("Independent", ProjectSettings())
    (asset,) = store.import_generated(parent.id, [path], lambda: None)
    short = asset.model_copy(update={"has_audio": False, "duration_us": 500000})
    updated = template.model_copy(
        update={
            "recipe": EditRecipe(
                beat_sync=True, shot_interval_ms=3000, background="fill"
            )
        }
    )
    report = compatibility(short, updated)
    assert report.compatible and len(report.warnings) >= 3
    assert not compatibility(
        short.model_copy(update={"kind": "image"}), updated
    ).compatible
    body = SaveTemplate(id=first.id, expected_version=1, template=updated)
    second = library.save(body)
    reopened = Library(ProjectStore(store.root, ffprobe))
    assert reopened.latest() == [second] and reopened.versions(first.id) == [2, 1]
    assert reopened.get(first.id, 1) == first
    with pytest.raises(EditConflict):
        reopened.save(body)

    def fail(*args):
        raise RenderFailed("test failure")

    monkeypatch.setattr("reelio_clipping.library.preview", fail)
    with pytest.raises(InvalidEdit, match="test failure"):
        reopened.save(body.model_copy(update={"expected_version": 2}))
    assert (
        reopened.latest() == [second] and len(list(path.parent.parent.iterdir())) == 2
    )
