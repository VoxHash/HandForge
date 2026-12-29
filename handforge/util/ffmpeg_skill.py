"""Thin FFmpeg skill wrapper: encode, then self-check duration with ffprobe.

Operator skill lives at AI/creative/ffmpeg-skill. This module is the HandForge
product wrapper: real ffmpeg/ffprobe only, no mocked media.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from handforge.util.ffmpeg import find_ffmpeg, find_ffprobe


class FfmpegSkillError(RuntimeError):
    pass


def probe_duration(path: str | Path) -> float:
    ffprobe = find_ffprobe()
    if not ffprobe:
        raise FfmpegSkillError("ffprobe not found")
    result = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        timeout=15,
        check=False,
    )
    if result.returncode != 0:
        raise FfmpegSkillError(result.stderr.strip() or "ffprobe failed")
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration") or 0)
    if duration <= 0:
        raise FfmpegSkillError(f"ffprobe reported non-positive duration for {path}")
    return duration


def transcode_checked(src: str | Path, dst: str | Path, extra_args: list[str] | None = None) -> float:
    ffmpeg = find_ffmpeg()
    if not ffmpeg:
        raise FfmpegSkillError("ffmpeg not found")
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error", "-i", str(src)]
    if extra_args:
        cmd.extend(extra_args)
    cmd.append(str(dst))
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    if result.returncode != 0:
        raise FfmpegSkillError(result.stderr.strip() or "ffmpeg failed")
    src_dur = probe_duration(src)
    dst_dur = probe_duration(dst)
    if abs(src_dur - dst_dur) > 0.25:
        raise FfmpegSkillError(
            f"duration mismatch after encode: src={src_dur:.3f}s dst={dst_dur:.3f}s"
        )
    return dst_dur
