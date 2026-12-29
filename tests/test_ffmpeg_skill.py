"""Real ffmpeg encode + ffprobe duration self-check."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from handforge.util.ffmpeg_skill import probe_duration, transcode_checked

pytestmark = pytest.mark.ffmpeg


def test_transcode_checked_matches_ffprobe_duration(require_ffmpeg, tmp_path: Path) -> None:
    ffmpeg, _ffprobe = require_ffmpeg
    src = tmp_path / "tone.wav"
    dst = tmp_path / "tone.flac"
    subprocess.run(
        [
            ffmpeg,
            "-y",
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=0.4",
            str(src),
        ],
        check=True,
        timeout=30,
    )
    src_dur = probe_duration(src)
    assert 0.3 <= src_dur <= 0.5
    dst_dur = transcode_checked(src, dst)
    assert abs(dst_dur - src_dur) <= 0.25
    assert dst.is_file() and dst.stat().st_size > 0
