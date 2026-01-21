#!/usr/bin/env python3
"""
Transcode an MP4 into a smaller "delivery" file while keeping the original.

Examples:
  python3 transcode_video.py --input videos/timelapse.mp4 --output videos/timelapse_small.mp4
  python3 transcode_video.py --input videos/timelapse.mp4 --output videos/timelapse_hevc.mp4 --codec libx265 --crf 28
  python3 transcode_video.py --input videos/timelapse.mp4 --output videos/timelapse_1080p.mp4 --max-width 1920 --crf 28
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path


def which(cmd: str) -> str:
    from shutil import which as _which

    p = _which(cmd)
    if not p:
        raise FileNotFoundError(f"{cmd} not found on PATH")
    return p


def main() -> int:
    ap = argparse.ArgumentParser(description="Transcode a video to a smaller MP4 (keeps original).")
    ap.add_argument("--input", required=True, help="Input video path (e.g. videos/timelapse.mp4)")
    ap.add_argument("--output", required=True, help="Output video path (e.g. videos/timelapse_small.mp4)")
    ap.add_argument(
        "--codec",
        default="libx264",
        choices=["libx264", "libx265"],
        help="Video codec (default: libx264). libx265 is smaller but slower and may be less compatible.",
    )
    ap.add_argument(
        "--crf",
        type=int,
        default=28,
        help="Quality factor (lower=better, larger=smaller). Good defaults: x264=26-30, x265=28-32.",
    )
    ap.add_argument(
        "--preset",
        default="medium",
        help="Encoder speed/efficiency preset (e.g. veryfast, fast, medium, slow, veryslow).",
    )
    ap.add_argument(
        "--max-width",
        type=int,
        default=0,
        help="If >0, downscale to this width (keeps aspect ratio, even dims). Example: 1920.",
    )
    ap.add_argument(
        "--fps",
        type=float,
        default=0.0,
        help="If >0, set output fps (e.g. 30). Leave 0 to keep source timing.",
    )
    args = ap.parse_args()

    inp = Path(args.input)
    out = Path(args.output)
    if not inp.exists():
        print(f"Input not found: {inp}", file=sys.stderr)
        return 2
    out.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg = which("ffmpeg")

    filters = []
    if args.max_width and args.max_width > 0:
        # keep aspect ratio; force even dimensions for encoders
        filters.append(f"scale={args.max_width}:-2")
    vf = ",".join(filters) if filters else ""

    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-i",
        str(inp),
        "-map",
        "0:v:0",
        "-an",
        "-c:v",
        args.codec,
        "-preset",
        args.preset,
        "-crf",
        str(args.crf),
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]
    if args.fps and args.fps > 0:
        cmd += ["-r", str(args.fps)]
    if vf:
        cmd += ["-vf", vf]
    cmd += ["-y", str(out)]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        msg = (proc.stderr.strip() or proc.stdout.strip() or "unknown ffmpeg error")
        print(f"ffmpeg failed: {msg}", file=sys.stderr)
        return proc.returncode or 1

    print(f"Wrote: {out}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

