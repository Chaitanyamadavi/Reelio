"""Benchmark the local Shorts API on a disposable project (Linux, FFmpeg with flite)."""

import argparse
import itertools
import json
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event, Thread
from time import monotonic, sleep
from uuid import uuid4

from verify_workflow import instance


def fixture(path):
    # Independent moving patterns separated by still footage, plus one spoken hook.
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=navy:s=384x216:r=12:d=360",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=384x216:r=12:d=360",
            "-f",
            "lavfi",
            "-i",
            "flite=text='Why was the door open? The cat finally found the switch. What a wonderful surprise.':voice=slt,adelay=9000,apad=whole_dur=360",
            "-filter_complex",
            "[1]hue=h=17*t[pattern];[0][pattern]overlay=enable='between(mod(t,24),7,16)'",
            "-threads",
            "2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-c:a",
            "aac",
            "-t",
            "360",
            path,
        ],
        check=True,
    )


def rss(pid, visited):
    if pid in visited:
        return 0
    visited.add(pid)
    folder = Path(f"/proc/{pid}")
    try:
        pages = int((folder / "statm").read_text().split()[1])
        children = set()
        for task in (folder / "task").glob("*/children"):
            try:
                children.update(int(n) for n in task.read_text().split())
            except OSError:
                pass
        return pages * os.sysconf("SC_PAGE_SIZE") + sum(
            rss(p, visited) for p in children
        )
    except (OSError, IndexError):
        return 0


@contextmanager
def stage(server, name):
    stop = Event()
    samples = []

    def monitor():
        while not stop.is_set():
            samples.append(rss(server.pid, set()))
            stop.wait(0.05)

    thread = Thread(target=monitor)
    thread.start()
    started = monotonic()
    try:
        yield
    finally:
        elapsed = monotonic() - started
        stop.set()
        thread.join()
        print(
            name,
            json.dumps(
                {
                    "seconds": round(elapsed, 3),
                    "peak_rss_mib": round(max(samples) / 2**20, 1),
                }
            ),
            flush=True,
        )


def benchmark(api, server, video, speech, count):
    def send(path, method="POST", **body):
        r = api.request(method, path, json=body, timeout=90)
        assert r.is_success, r.text[:800]
        return r.json()

    def wait(path, target="succeeded"):
        deadline = monotonic() + 300
        while monotonic() < deadline:
            data = api.get(path).raise_for_status().json()
            items = data.get("items", [data])
            if all(i["status"] == target for i in items):
                return data
            assert all(i["status"] in ("queued", "running", target) for i in items), (
                str(data)[:2000]
            )
            sleep(0.1)
        raise TimeoutError(path)

    with stage(server, "Import"):
        project = send("/api/projects", name="Shorts benchmark")["id"]
        root = f"/api/projects/{project}"
        asset = (
            api.post(
                root + "/assets?filename=fixture.mp4",
                content=video.read_bytes(),
                headers={"content-type": "application/octet-stream"},
            )
            .raise_for_status()
            .json()["id"]
        )
    base = root + "/clipping"
    with stage(server, "Analyze"):
        job = send(
            base + "/highlights/analysis",
            asset_id=asset,
            faces=True,
            full_transcription=False,
        )
        path = base + "/analyses/" + job["id"]
        analysis = wait(path)
    with stage(server, "Rank"):
        result = send(
            path + "/highlights",
            revision=analysis["candidate_revision"],
            target=15,
            window={"min_seconds": 15, "max_seconds": 25},
        )
        picks = sorted(result["items"], key=lambda p: p["start_us"])
        print("Moments", [p["moment_us"] / 1e6 for p in picks], flush=True)
        assert len(picks) == 15, result["reason"]
        assert all(a["end_us"] <= b["start_us"] for a, b in itertools.pairwise(picks))
        assert all(
            p["start_us"] <= (12 + 24 * i) * 1e6 < p["end_us"]
            for i, p in enumerate(picks)
        )
    with stage(server, "Build 15 timelines"):
        made = send(
            path + "/shorts",
            revision=result["revision"],
            candidate_ids=[p["id"] for p in picks],
            style={"name": "Tracked", "cut": "balanced", "camera": "auto"},
            output={"width": 720, "fps": 30},
        )
        shorts = [i["short"] for i in made["items"]]
        assert all(shorts), [i["error"] for i in made["items"]]
        assert len({s["project_id"] for s in shorts}) == 15
        assert all(15e6 <= s["duration_us"] <= 25e6 for s in shorts)
    first = shorts[0]
    short_root = "/api/projects/" + first["project_id"]
    if speech:
        with stage(server, "Transcribe and caption first short"):
            url = short_root + "/workflows"
            run = send(
                url + "/media",
                request_id=str(uuid4()),
                revision=first["revision"],
                asset_id=asset,
                action={
                    "kind": "clip_speech",
                    "model": "tiny",
                    "start_us": first["start_us"]
                    if first["start_us"] is not None
                    else picks[0]["start_us"],
                    "end_us": first["end_us"] or picks[0]["end_us"],
                },
            )
            job_path = url + "/" + run["id"]
            wait(job_path, "approval")
            api.post(
                job_path + "/tasks/analysis/approve",
                headers={
                    "origin": str(api.base_url).rstrip("/"),
                    "sec-fetch-site": "same-origin",
                },
            ).raise_for_status()
            task = wait(job_path)["tasks"]["analysis"]
            assert task["artifact"]["segments"]
            shorts[0] = send(
                base + "/shorts/" + first["project_id"] + "/captions",
                "PUT",
                revision=first["revision"],
                run_id=run["id"],
            )
            assert shorts[0]["captioned"]
    with stage(server, "Preview"):
        preview = send(
            base + "/shorts/" + first["project_id"] + "/preview",
            revision=shorts[0]["revision"],
            mode="eco",
            format="vertical",
        )
        wait(short_root + "/exports/" + preview["id"])
    with stage(server, f"Export {count} vertical MP4s"):
        batch = send(
            base + "/batches",
            items=[
                {
                    "project_id": s["project_id"],
                    "revision": s["revision"],
                    "name": f"Short-{i + 1}",
                    "format": "vertical",
                }
                for i, s in enumerate(shorts[:count])
            ],
        )
        batch_url = base + "/batches/" + batch["id"]
        wait(batch_url)
    for short in shorts[:count]:
        content = (
            api.get(batch_url + "/" + short["project_id"] + "/video")
            .raise_for_status()
            .content
        )
        probe = json.loads(
            subprocess.check_output(
                ["ffprobe", "-v", "error", "-of", "json", "-show_streams", "-"],
                input=content,
            )
        )
        stream = next(s for s in probe["streams"] if s["codec_type"] == "video")
        assert (stream["width"], stream["height"]) == (720, 1280)
        assert abs(float(stream["duration"]) - short["duration_us"] / 1e6) < 0.05
        assert any(s["codec_type"] == "audio" for s in probe["streams"])
    assert api.get(root + "/snapshot").json()["revision"] == 0
    print(f"Verified {count} MP4s and unchanged source timeline", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--speech", action="store_true", help="Use a cached tiny Whisper model"
    )
    parser.add_argument("--exports", type=int, choices=range(1, 16), default=2)
    args = parser.parse_args()
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        video = folder / "fixture.mp4"
        fixture(video)
        with instance(folder) as (api, server):
            try:
                benchmark(api, server, video, args.speech, args.exports)
            except Exception:
                print((folder / "api.log").read_text()[-1400:])
                raise
