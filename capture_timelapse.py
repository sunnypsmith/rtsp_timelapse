#!/usr/bin/env python3
"""
Capture periodic still images from CCTV cameras (HTTP snapshot URLs and/or RTSP streams)
to build a timelapse later with ffmpeg.

Outputs (by default):
  captures/<camera_name>/<YYYY-MM-DD>/<YYYYMMDD_HHMMSS>.jpg
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import random
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

import requests
import yaml
from PIL import Image, ImageDraw, ImageFont


def _now_local() -> dt.datetime:
    return dt.datetime.now().astimezone()


def _safe_name(name: str) -> str:
    name = name.strip()
    if not name:
        return "camera"
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", name)


def _redact_rtsp_credentials(text: str) -> str:
    # Redact credentials in strings like:
    #   rtsp://user:pass@host:554/path
    # Also handles empty user/pass segments conservatively.
    return re.sub(r"rtsp://[^/\s:@]*:[^@\s/]*@", "rtsp://***:***@", text)


def _mkdir(path: Path) -> None:
    path.mkdir(parents=True, exist_ok=True)


def _atomic_write_bytes(target: Path, data: bytes) -> None:
    tmp = target.with_suffix(target.suffix + ".tmp")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, target)


def _which(cmd: str) -> Optional[str]:
    return shutil.which(cmd)


def _as_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except Exception:
        return default


def _as_float(value: Any, default: float) -> float:
    try:
        return float(value)
    except Exception:
        return default


@dataclass(frozen=True)
class Camera:
    name: str
    type: str  # "http" or "rtsp"
    url: str

    timeout_seconds: float = 10.0
    retries: int = 2
    retry_backoff_seconds: float = 1.5

    # HTTP-only
    verify_tls: bool = True
    headers: Dict[str, str] = None  # type: ignore[assignment]

    # RTSP-only
    transport: str = "tcp"  # tcp|udp
    ffmpeg_input_args: List[str] = None  # type: ignore[assignment]
    ffmpeg_output_args: List[str] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        # dataclass + mutable defaults
        object.__setattr__(self, "headers", self.headers or {})
        object.__setattr__(self, "ffmpeg_input_args", self.ffmpeg_input_args or [])
        object.__setattr__(self, "ffmpeg_output_args", self.ffmpeg_output_args or [])


@dataclass(frozen=True)
class Config:
    output_dir: Path
    interval_seconds: float
    jitter_seconds: float
    subdir_format: str
    filename_format: str
    timestamp_overlay: bool
    timestamp_format: str
    timestamp_font_size: int
    timestamp_margin_px: int
    location_overlay: bool
    location_text: str
    cameras: List[Camera]


def load_config(path: Path) -> Config:
    with open(path, "r", encoding="utf-8") as f:
        raw = yaml.safe_load(f) or {}

    output_dir = Path(raw.get("output_dir", "./captures"))
    interval_seconds = _as_float(raw.get("interval_seconds", 30), 30.0)
    jitter_seconds = _as_float(raw.get("jitter_seconds", 0), 0.0)
    subdir_format = str(raw.get("subdir_format", "%Y-%m-%d"))
    filename_format = str(raw.get("filename_format", "%Y%m%d_%H%M%S"))
    timestamp_overlay = bool(raw.get("timestamp_overlay", False))
    timestamp_format = str(raw.get("timestamp_format", "%Y-%m-%d %H:%M:%S %Z"))
    timestamp_font_size = _as_int(raw.get("timestamp_font_size", 28), 28)
    timestamp_margin_px = _as_int(raw.get("timestamp_margin_px", 16), 16)
    location_overlay = bool(raw.get("location_overlay", False))
    location_text = str(raw.get("location_text", "")).strip()

    cams_raw = raw.get("cameras", [])
    if not isinstance(cams_raw, list) or not cams_raw:
        raise ValueError("config must contain a non-empty 'cameras:' list")

    cameras: List[Camera] = []
    for i, c in enumerate(cams_raw):
        if not isinstance(c, dict):
            raise ValueError(f"camera entry #{i} must be a mapping")
        name = _safe_name(str(c.get("name", f"camera_{i}")))
        cam_type = str(c.get("type", "")).lower().strip()
        url = str(c.get("url", "")).strip()
        if cam_type not in {"http", "rtsp"}:
            raise ValueError(f"camera '{name}': type must be 'http' or 'rtsp'")
        if not url:
            raise ValueError(f"camera '{name}': url is required")

        cam = Camera(
            name=name,
            type=cam_type,
            url=url,
            timeout_seconds=_as_float(c.get("timeout_seconds", 10), 10.0),
            retries=_as_int(c.get("retries", 2), 2),
            retry_backoff_seconds=_as_float(c.get("retry_backoff_seconds", 1.5), 1.5),
            verify_tls=bool(c.get("verify_tls", True)),
            headers=dict(c.get("headers", {}) or {}),
            transport=str(c.get("transport", "tcp")).lower().strip() or "tcp",
            ffmpeg_input_args=list(c.get("ffmpeg_input_args", []) or []),
            ffmpeg_output_args=list(c.get("ffmpeg_output_args", []) or []),
        )
        cameras.append(cam)

    return Config(
        output_dir=output_dir,
        interval_seconds=interval_seconds,
        jitter_seconds=jitter_seconds,
        subdir_format=subdir_format,
        filename_format=filename_format,
        timestamp_overlay=timestamp_overlay,
        timestamp_format=timestamp_format,
        timestamp_font_size=timestamp_font_size,
        timestamp_margin_px=timestamp_margin_px,
        location_overlay=location_overlay,
        location_text=location_text,
        cameras=cameras,
    )


def build_output_path(cfg: Config, cam: Camera, when: dt.datetime) -> Path:
    subdir = when.strftime(cfg.subdir_format)
    fname = when.strftime(cfg.filename_format) + ".jpg"
    return cfg.output_dir / cam.name / subdir / fname


def capture_http(cam: Camera, out_path: Path) -> None:
    # stream=False to keep it simple and robust for small images
    resp = requests.get(
        cam.url,
        headers=cam.headers,
        timeout=cam.timeout_seconds,
        verify=cam.verify_tls,
    )
    resp.raise_for_status()
    data = resp.content
    if not data:
        raise RuntimeError("empty response body")
    # best-effort validation
    content_type = (resp.headers.get("Content-Type") or "").lower()
    if "image" not in content_type and not data.startswith(b"\xff\xd8\xff"):
        raise RuntimeError(f"unexpected content-type={content_type!r} (not an image?)")

    _mkdir(out_path.parent)
    _atomic_write_bytes(out_path, data)


def capture_rtsp(cam: Camera, out_path: Path) -> None:
    ffmpeg = _which("ffmpeg")
    if not ffmpeg:
        raise RuntimeError(
            "ffmpeg is required for RTSP cameras but was not found on PATH "
            "(install it, e.g. 'sudo apt-get install -y ffmpeg')"
        )

    _mkdir(out_path.parent)
    # Keep the final image extension on the temp file so ffmpeg can infer format.
    # e.g. 20260121_110643.tmp.jpg instead of 20260121_110643.jpg.tmp
    tmp = out_path.with_name(out_path.stem + ".tmp" + out_path.suffix)

    # ffmpeg timeouts are usually in microseconds
    rw_timeout_us = str(int(max(1.0, cam.timeout_seconds) * 1_000_000))

    cmd: List[str] = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
    ]

    if cam.transport in {"tcp", "udp"}:
        cmd += ["-rtsp_transport", cam.transport]

    # Compatibility note:
    # - Some ffmpeg builds don't accept -rw_timeout in this context.
    # - -stimeout is widely supported for RTSP and sets socket timeout (microseconds).
    cmd += ["-stimeout", rw_timeout_us]
    cmd += cam.ffmpeg_input_args
    cmd += ["-i", cam.url]

    # Grab 1 frame, reasonable quality.
    cmd += [
        "-frames:v",
        "1",
        "-q:v",
        "2",
        "-an",
    ]
    cmd += cam.ffmpeg_output_args
    cmd += ["-y", str(tmp)]

    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raw_msg = (proc.stderr.strip() or proc.stdout.strip() or "unknown error")
        msg = _redact_rtsp_credentials(raw_msg)
        raise RuntimeError(f"ffmpeg failed: {msg}")

    os.replace(tmp, out_path)


def _load_overlay_font(cfg: Config) -> ImageFont.ImageFont:
    # Font: try a commonly available system font, fall back to PIL default.
    for p in (
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    ):
        try:
            if Path(p).exists():
                return ImageFont.truetype(p, cfg.timestamp_font_size)
        except Exception:
            pass
    return ImageFont.load_default()


def _draw_label(
    *,
    base: Image.Image,
    text: str,
    font: ImageFont.ImageFont,
    anchor: str,  # "lr" or "ll"
    margin: int,
) -> Image.Image:
    if not text:
        return base

    base = base.convert("RGBA")
    draw = ImageDraw.Draw(base)
    bbox = draw.textbbox((0, 0), text, font=font)
    # Note: bbox can have negative top/left depending on font metrics.
    # We'll offset the draw position by (-bbox[0], -bbox[1]) so the text
    # visually sits within the background rectangle.
    text_w = bbox[2] - bbox[0]
    text_h = bbox[3] - bbox[1]

    pad_x = 10
    pad_y = 6

    y2 = base.height - margin
    y1 = y2 - text_h - 2 * pad_y
    y1 = max(margin, y1)

    if anchor == "lr":
        x2 = base.width - margin
        x1 = x2 - text_w - 2 * pad_x
        x1 = max(margin, x1)
    elif anchor == "ll":
        x1 = margin
        x2 = x1 + text_w + 2 * pad_x
        x2 = min(base.width - margin, x2)
    else:
        return base

    overlay = Image.new("RGBA", base.size, (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)
    odraw.rounded_rectangle((x1, y1, x2, y2), radius=8, fill=(0, 0, 0, 140))
    base = Image.alpha_composite(base, overlay)

    draw = ImageDraw.Draw(base)
    draw.text(
        (x1 + pad_x - bbox[0], y1 + pad_y - bbox[1]),
        text,
        font=font,
        fill=(255, 255, 255, 255),
    )
    return base


def overlay_labels(cfg: Config, image_path: Path, when: dt.datetime) -> None:
    """
    Draw:
    - timestamp (lower-right), if enabled
    - location text (lower-left), if enabled
    """
    stamp = when.strftime(cfg.timestamp_format) if cfg.timestamp_overlay else ""
    loc = cfg.location_text if cfg.location_overlay else ""
    if not stamp and not loc:
        return

    img = Image.open(image_path)
    img = img.convert("RGBA")

    margin = max(0, int(cfg.timestamp_margin_px))
    font = _load_overlay_font(cfg)
    if loc:
        img = _draw_label(base=img, text=loc, font=font, anchor="ll", margin=margin)
    if stamp:
        img = _draw_label(base=img, text=stamp, font=font, anchor="lr", margin=margin)

    # Save back as JPEG (RGB)
    out_rgb = img.convert("RGB")
    tmp = image_path.with_name(image_path.stem + ".stamp_tmp" + image_path.suffix)
    out_rgb.save(tmp, format="JPEG", quality=92)
    os.replace(tmp, image_path)


def capture_one(cfg: Config, cam: Camera) -> Optional[Path]:
    when = _now_local()
    out_path = build_output_path(cfg, cam, when)

    last_err: Optional[BaseException] = None
    for attempt in range(cam.retries + 1):
        try:
            if cam.type == "http":
                capture_http(cam, out_path)
            elif cam.type == "rtsp":
                capture_rtsp(cam, out_path)
            else:
                raise RuntimeError(f"unsupported camera type: {cam.type}")

            overlay_labels(cfg, out_path, when)
            return out_path
        except BaseException as e:
            last_err = e
            if attempt < cam.retries:
                sleep_s = cam.retry_backoff_seconds * (2**attempt)
                time.sleep(sleep_s)
            else:
                break

    print(f"[{_now_local().isoformat()}] ERROR {cam.name}: {last_err}", file=sys.stderr)
    return None


def iter_cycle(cameras: Iterable[Camera]) -> Iterable[Camera]:
    # simple stable ordering
    return cameras


def main() -> int:
    ap = argparse.ArgumentParser(description="Capture timelapse frames from CCTV cameras.")
    ap.add_argument(
        "--config",
        default="config.yaml",
        help="Path to YAML config (default: config.yaml)",
    )
    ap.add_argument(
        "--once",
        action="store_true",
        help="Capture one frame per camera and exit",
    )
    ap.add_argument(
        "--duration-seconds",
        type=float,
        default=0.0,
        help="If >0, run for this many seconds and then exit",
    )
    args = ap.parse_args()

    cfg = load_config(Path(args.config))

    if cfg.interval_seconds <= 0:
        print("interval_seconds must be > 0", file=sys.stderr)
        return 2
    if cfg.jitter_seconds < 0:
        print("jitter_seconds must be >= 0", file=sys.stderr)
        return 2

    start = time.monotonic()

    def time_left() -> float:
        if args.duration_seconds and args.duration_seconds > 0:
            return args.duration_seconds - (time.monotonic() - start)
        return float("inf")

    def maybe_jitter() -> None:
        if cfg.jitter_seconds > 0:
            time.sleep(random.uniform(0, cfg.jitter_seconds))

    if args.once:
        maybe_jitter()
        for cam in iter_cycle(cfg.cameras):
            p = capture_one(cfg, cam)
            if p:
                print(f"[{_now_local().isoformat()}] OK {cam.name}: {p}")
        return 0

    next_tick = time.monotonic()
    while time_left() > 0:
        maybe_jitter()
        for cam in iter_cycle(cfg.cameras):
            p = capture_one(cfg, cam)
            if p:
                print(f"[{_now_local().isoformat()}] OK {cam.name}: {p}")

        next_tick += cfg.interval_seconds
        sleep_s = next_tick - time.monotonic()
        if sleep_s > 0:
            time.sleep(sleep_s)
        else:
            # if we're behind (slow cameras), don't try to "catch up" aggressively
            next_tick = time.monotonic()

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

