from uuid import uuid4

from reelio_clipping.candidates import Source, score
from reelio_clipping.models import CandidateRequest, Segment
from reelio_core.models import MediaAsset, TimedText, WordTiming


def test_excerpt_and_topics_use_words_inside_the_candidate():
    asset = MediaAsset(
        filename="Episode.wav", kind="audio", has_audio=True, duration_us=10_000_000
    )
    segment = Segment(
        asset_id=asset.id,
        cue=TimedText(
            text="Missing setup explains the process and the surprise.",
            start_us=500_000,
            end_us=7_000_000,
            words=tuple(
                WordTiming(
                    text=word,
                    start_us=index * 700_000 + 500_000,
                    end_us=index * 700_000 + 1_100_000,
                )
                for index, word in enumerate(
                    "Missing setup explains the process and the surprise.".split()
                )
            ),
        ),
    )
    source = Source(asset=asset, cues=[segment])
    clip = score(
        source,
        1_800_000,
        4_800_000,
        CandidateRequest(
            revision=0, duration_us=3_000_000, topics=("setup", "process", "surprise")
        ),
        "podcast",
        uuid4(),
    )
    assert clip.excerpt == "explains the process and"
    assert clip.components["topic"] == 0.333
    assert "Matches topics process." in clip.explanations


def test_question_answer_credit_requires_the_prompt_and_reply():
    asset = MediaAsset(
        filename="Interview.wav", kind="audio", has_audio=True, duration_us=10_000_000
    )
    source = Source(
        asset=asset,
        cues=[
            Segment(
                asset_id=asset.id,
                cue=TimedText(
                    text="Why does the lamp glow?", start_us=500_000, end_us=2_000_000
                ),
                question=True,
            ),
            Segment(
                asset_id=asset.id,
                cue=TimedText(
                    text="Because light bounces off the fold.",
                    start_us=2_400_000,
                    end_us=4_400_000,
                ),
                answer_likely=True,
            ),
        ],
    )
    settings = CandidateRequest(revision=0, duration_us=5_000_000)
    job = uuid4()
    exchange = score(source, 0, 5_000_000, settings, "interview", job)
    missing_prompt = score(source, 1_000_000, 6_000_000, settings, "interview", job)
    missing_reply = score(source, 0, 4_000_000, settings, "interview", job)

    assert "Contains a likely question-and-answer exchange." in exchange.explanations
    assert "Opens with a transcript question." in exchange.explanations
    assert "lamp" not in missing_prompt.excerpt
    assert "fold" not in missing_reply.excerpt
    assert all(
        "Contains a likely question-and-answer exchange." not in clip.explanations
        for clip in (missing_prompt, missing_reply)
    )
    assert exchange.components["context"] > max(
        missing_prompt.components["context"],
        missing_reply.components["context"],
    )
