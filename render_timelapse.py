#!/usr/bin/env python3
"""
Render captured JPG frames into an MP4 timelapse.

Default input layout (from capture_timelapse.py):
  captures/<camera_name>/<YYYY-MM-DD>/<YYYYMMDD_HHMMSS>.jpg

This script builds a stable, sorted ffmpeg concat list to avoid glob ordering issues.
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import List


def find_frames(input_dir: Path) -> List[Path]:
    if not input_dir.exists():
        raise FileNotFoundError(f"input_dir does not exist: {input_dir}")
    if not input_dir.is_dir():
        raise NotADirectoryError(f"input_dir is not a directory: {input_dir}")

    frames = sorted(p for p in input_dir.iterdir() if p.is_file() and p.suffix.lower() == ".jpg")
    # Filter out any temp artifacts if present
    frames = [p for p in frames if not p.name.endswith(".tmp.jpg")]
    return frames


def write_concat_list(frames: List[Path], list_path: Path) -> None:
    # ffmpeg concat demuxer format:
    # file '/abs/path/to/frame.jpg'
    with open(list_path, "w", encoding="utf-8") as f:
        for p in frames:
            # Escape single quotes for ffmpeg concat list:
            # ' becomes '\'' (end quote, escaped quote, reopen)
            s = str(p.resolve())
            s = s.replace("'", "'\\''")
            f.write(f"file '{s}'\n")


def which(cmd: str) -> str:
    from shutil import which as _which  # lazy import

    p = _which(cmd)
    if not p:
        raise FileNotFoundError(f"{cmd} not found on PATH")
    return p


def main() -> int:
    ap = argparse.ArgumentParser(description="Render captured frames into an MP4 timelapse.")
    ap.add_argument(
        "--camera",
        default="",
        help="Camera name under captures/<camera>/ (optional if --input-dir provided)",
    )
    ap.add_argument(
        "--date",
        default="",
        help="Date folder under captures/<camera>/<date>/ (YYYY-MM-DD). Optional if --input-dir provided",
    )
    ap.add_argument(
        "--input-dir",
        default="",
        help="Directory containing .jpg frames (overrides --camera/--date)",
    )
    ap.add_argument(
        "--captures-dir",
        default="captures",
        help="Base captures directory (default: captures)",
    )
    ap.add_argument(
        "--fps",
        type=float,
        default=30.0,
        help="Output video framerate (default: 30)",
    )
    ap.add_argument(
        "--crf",
        type=int,
        default=20,
        help="H.264 quality (lower=better, larger=smaller). Default: 20",
    )
    ap.add_argument(
        "--output",
        default="",
        help="Output .mp4 path (default: output/<camera>_<date>.mp4 or output/timelapse.mp4)",
    )
    args = ap.parse_args()

    if args.input_dir:
        input_dir = Path(args.input_dir)
        default_name = "timelapse"
    else:
        if not args.camera or not args.date:
            print("Provide --input-dir or both --camera and --date", file=sys.stderr)
            return 2
        input_dir = Path(args.captures_dir) / args.camera / args.date
        default_name = f"{args.camera}_{args.date}"

    frames = find_frames(input_dir)
    if not frames:
        print(f"No .jpg frames found in {input_dir}", file=sys.stderr)
        return 1

    # Default output folder: videos/ off the main timelapse directory
    out_path = Path(args.output) if args.output else Path("videos") / f"{default_name}.mp4"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    ffmpeg = which("ffmpeg")

    with tempfile.TemporaryDirectory(prefix="timelapse_concat_") as td:
        list_path = Path(td) / "frames.txt"
        write_concat_list(frames, list_path)

        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_path),
            "-r",
            str(args.fps),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-crf",
            str(args.crf),
            "-movflags",
            "+faststart",
            "-y",
            str(out_path),
        ]

        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            msg = (proc.stderr.strip() or proc.stdout.strip() or "unknown ffmpeg error")
            print(f"ffmpeg failed: {msg}", file=sys.stderr)
            return proc.returncode or 1

    print(f"Wrote: {out_path}  (frames: {len(frames)})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

