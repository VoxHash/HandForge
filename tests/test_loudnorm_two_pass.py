"""Two-pass EBU R128 loudness normalization (FFmpeg loudnorm measure → linear apply)."""

from __future__ import annotations

import subprocess
import time
from pathlib import Path

import pytest

from handforge.util.audio_filters import build_audio_filter_graph, parse_loudnorm_json
from handforge.util.ffmpeg import build_loudnorm_measure_cmd, measure_loudnorm

# Level-modulated sine: nonzero LRA and low crest factor, so loudnorm can go linear
# (af_loudnorm.c requires measured_LRA != 0 and offset + TP <= target TP).
MODULATED_SINE = "sine=frequency=440:duration=20,volume='0.03+0.025*sin(2*PI*t/10)':eval=frame"

# Stderr tail from FFmpeg n9.1 loudnorm=I=-16.0:TP=-1.5:LRA=11:print_format=json on MODULATED_SINE.
FFMPEG_JSON_STDERR = """[out#0/null @ 0x55cd362b4900] video:0KiB audio:7500KiB
{
\t"input_i" : "-50.25",
\t"input_tp" : "-43.25",
\t"input_lra" : "10.90",
\t"input_thresh" : "-61.41",
\t"output_i" : "-17.15",
\t"output_tp" : "-10.03",
\t"output_lra" : "10.00",
\t"output_thresh" : "-27.82",
\t"normalization_type" : "dynamic",
\t"target_offset" : "1.15"
}
"""


def test_parse_loudnorm_json_maps_to_second_pass_options():
    assert parse_loudnorm_json(FFMPEG_JSON_STDERR) == {
        "measured_I": -50.25,
        "measured_TP": -43.25,
        "measured_LRA": 10.90,
        "measured_thresh": -61.41,
        "offset": 1.15,
    }


def test_parse_loudnorm_json_rejects_silence_and_garbage():
    silent = FFMPEG_JSON_STDERR.replace('"-50.25"', '"-inf"')
    assert parse_loudnorm_json(silent) is None
    assert parse_loudnorm_json("") is None
    assert parse_loudnorm_json("Conversion failed!") is None
    assert parse_loudnorm_json(FFMPEG_JSON_STDERR.replace("input_lra", "lra")) is None


def test_filter_graph_single_pass_unchanged_and_two_pass_linear():
    assert build_audio_filter_graph(normalize_lufs=True, target_lufs=-16.0) == [
        "loudnorm=I=-16.0:TP=-1.5:LRA=11"
    ]
    assert build_audio_filter_graph(
        normalize_lufs=True, target_lufs=-16.0, loudnorm_print_json=True
    ) == ["loudnorm=I=-16.0:TP=-1.5:LRA=11:print_format=json"]

    measured = parse_loudnorm_json(FFMPEG_JSON_STDERR)
    (second,) = build_audio_filter_graph(
        normalize_lufs=True, target_lufs=-16.0, loudnorm_measured=measured
    )
    assert second == (
        "loudnorm=I=-16.0:TP=-1.5:LRA=11:measured_I=-50.25:measured_TP=-43.25:"
        "measured_LRA=10.90:measured_thresh=-61.41:offset=1.15:linear=true"
    )
    # Measured stats are ignored when normalization is off.
    assert build_audio_filter_graph(loudnorm_measured=measured) == []


def test_measure_cmd_audio_output_keeps_trim_and_prefilters(require_ffmpeg):
    cmd = build_loudnorm_measure_cmd(
        "/media/in.mp4",
        "mp3",
        target_lufs=-14.0,
        trim_start=2.0,
        trim_end=5.0,
        denoise_enabled=True,
    )
    assert cmd[-3:] == ["-f", "null", "-"]
    af = cmd[cmd.index("-af") + 1]
    assert af.startswith("afftdn=")
    assert af.endswith("loudnorm=I=-14.0:TP=-1.5:LRA=11:print_format=json")
    assert "-vn" in cmd
    ss = cmd.index("-ss")
    assert cmd[ss : ss + 4] == ["-ss", "2.0", "-t", "3.0"]
    assert ss > cmd.index("-i")


def test_measure_cmd_video_output_maps_selected_audio_track(require_ffmpeg):
    cmd = build_loudnorm_measure_cmd(
        "/media/in.mkv",
        "mp4",
        audio_track=1,
        video_trim_start=10.0,
        video_trim_end=25.0,
        trim_start=3.0,
    )
    assert cmd.index("-ss") < cmd.index("-i")
    assert cmd[cmd.index("-t") + 1] == "15.0"
    assert cmd[cmd.index("-map") + 1] == "0:a:1"
    assert "-vn" not in cmd
    # Audio-only trim is not applied to video outputs (matches build_ffmpeg_cmd).
    assert cmd.count("-ss") == 1


def _integrated_loudness(path: Path) -> float:
    measured = measure_loudnorm(build_loudnorm_measure_cmd(str(path), "wav", target_lufs=-16.0))
    assert measured is not None
    return measured["measured_I"]


@pytest.mark.ffmpeg
def test_worker_two_pass_hits_target_loudness(qapp, require_ffmpeg, tmp_path):
    """End-to-end: quiet modulated tone → Worker two-pass loudnorm → output near target."""
    from PyQt6.QtCore import QCoreApplication

    from handforge.core.models import Job
    from handforge.core.orchestrator import Worker

    ffmpeg, _ffprobe = require_ffmpeg
    src = tmp_path / "quiet.wav"
    gen = subprocess.run(
        [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            MODULATED_SINE,
            "-ar",
            "48000",
            "-y",
            str(src),
        ],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert gen.returncode == 0, gen.stderr
    before = _integrated_loudness(src)
    assert before < -30.0

    out_dir = tmp_path / "out"
    out_dir.mkdir()
    job = Job(
        src=str(src),
        dst_dir=str(out_dir),
        format="flac",
        mode="Lossless",
        sample_rate="48000",
        normalize_lufs=True,
        target_lufs=-16.0,
        loudnorm_two_pass=True,
    )
    done, logs = [], []
    worker = Worker(1, job, {"on_exists": "overwrite", "ewma_alpha": 0.3})
    worker.sig_done.connect(lambda *a: done.append(a))
    worker.sig_log.connect(lambda _wid, line: logs.append(line))
    worker.start()
    deadline = time.time() + 120
    while not done and time.time() < deadline:
        QCoreApplication.processEvents()
        time.sleep(0.05)
    worker.wait(5000)

    assert done, "Worker did not finish"
    _wid, success, message, output_path = done[0]
    assert success is True, message
    assert any("applying linear loudnorm" in line for line in logs), logs
    after = _integrated_loudness(Path(output_path))
    assert abs(after - (-16.0)) <= 1.0, (before, after)
