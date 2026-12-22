"""Generate paired FFmpeg filters from one bounded source-clock envelope."""

from reelio_core.recipe import SpeedRamp


def ramp_filters(ramp: SpeedRamp, source_start: int, duration: int, rate: int):
    step = ramp.step_us
    start = ramp.center_us - source_start - 4 * step
    if start < 100_000 or start + 8 * step > duration - 100_000:
        # Trimming or splitting through a ramp must never shift the next clip.
        return "", ""
    # The two halves each integrate to four steps. Both the impact and the
    # following shot stay on their original beat. Keep the audio pitch intact.
    half = (-0.20, -0.40, -0.10, 0.70)
    slopes = [1 + ramp.strength * d for d in (*half, *reversed(half))]
    boundaries = [0, *(start + i * step for i in range(9)), duration]
    expression = "PTS"
    for index, slope in enumerate(slopes):
        left = boundaries[index + 1]
        expression += f"+({slope - 1:.8f})*clip(PTS-{left},0,{step})"
    video = f"settb=AVTB,setpts='{expression}',"
    audio = "asplit=10" + "".join(f"[a{i}]" for i in range(10)) + ";"
    cursor = 0
    for i, (left, right, slope) in enumerate(
        zip(boundaries[:-1], boundaries[1:], [1, *slopes, 1], strict=True)
    ):
        size = round((right - left) * slope * rate / 1e6)
        if i == 9:
            size = round(duration * rate / 1e6) - cursor
        cursor += size
        audio += f"[a{i}]atrim=start_sample={round(left * rate / 1e6)}:end_sample={round(right * rate / 1e6)},asetpts=PTS-STARTPTS,"
        if slope != 1:
            audio += f"atempo={1 / slope:.9f},"
        audio += f"apad,atrim=end_sample={size}[r{i}];"
    audio += "".join(f"[r{i}]" for i in range(10)) + "concat=n=10:v=0:a=1,"
    return video, audio
