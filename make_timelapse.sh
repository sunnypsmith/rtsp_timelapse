#!/usr/bin/env bash
set -euo pipefail

# Render frames -> master MP4, then transcode -> smaller share MP4.
#
# Examples:
#   ./make_timelapse.sh --camera snowstorm_cam --date 2026-01-21
#   ./make_timelapse.sh --input-dir "captures/snowstorm_cam/2026-01-21"
#
# Output:
#   videos/<name>.mp4        (master)
#   videos/<name>_small.mp4  (share)

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

CAMERA=""
DATE=""
INPUT_DIR=""
CAPTURES_DIR="captures"
FPS="30"
CRF_MASTER="20"
CRF_SMALL="28"
PRESET_MASTER="medium"
PRESET_SMALL="fast"
CODEC_SMALL="libx264"   # libx264|libx265
MAX_WIDTH_SMALL="0"     # e.g. 1920 to downscale
NAME=""

usage() {
  cat <<'EOF'
Usage:
  make_timelapse.sh (--camera NAME --date YYYY-MM-DD | --input-dir DIR) [options]

Required (choose one):
  --camera NAME           Camera folder under captures/ (e.g. snowstorm_cam)
  --date YYYY-MM-DD       Date folder (e.g. 2026-01-21)
  --input-dir DIR         Directory containing .jpg frames (overrides --camera/--date)

Options:
  --captures-dir DIR      Base captures directory (default: captures)
  --name NAME             Base output name (default: <camera>_<date> or timelapse)
  --fps N                 Output fps (default: 30)

  --crf-master N          Master CRF (default: 20)
  --preset-master PRESET  Master preset (default: medium)

  --crf-small N           Small/share CRF (default: 28)
  --preset-small PRESET   Small/share preset (default: fast)
  --codec-small CODEC     libx264 or libx265 (default: libx264)
  --max-width-small N     Downscale to max width (e.g. 1920). 0 = no scale (default: 0)

Outputs (in videos/):
  <name>.mp4
  <name>_small.mp4
EOF
}

die() { echo "ERROR: $*" >&2; exit 2; }

while [[ $# -gt 0 ]]; do
  case "$1" in
    --camera) CAMERA="${2:-}"; shift 2 ;;
    --date) DATE="${2:-}"; shift 2 ;;
    --input-dir) INPUT_DIR="${2:-}"; shift 2 ;;
    --captures-dir) CAPTURES_DIR="${2:-}"; shift 2 ;;
    --name) NAME="${2:-}"; shift 2 ;;
    --fps) FPS="${2:-}"; shift 2 ;;
    --crf-master) CRF_MASTER="${2:-}"; shift 2 ;;
    --preset-master) PRESET_MASTER="${2:-}"; shift 2 ;;
    --crf-small) CRF_SMALL="${2:-}"; shift 2 ;;
    --preset-small) PRESET_SMALL="${2:-}"; shift 2 ;;
    --codec-small) CODEC_SMALL="${2:-}"; shift 2 ;;
    --max-width-small) MAX_WIDTH_SMALL="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "Unknown arg: $1 (try --help)" ;;
  esac
done

cd "$ROOT_DIR"

command -v python3 >/dev/null 2>&1 || die "python3 not found"
command -v ffmpeg >/dev/null 2>&1 || die "ffmpeg not found (install it: sudo apt-get install -y ffmpeg)"

RENDER_ARGS=()
if [[ -n "$INPUT_DIR" ]]; then
  RENDER_ARGS+=(--input-dir "$INPUT_DIR")
  [[ -z "$NAME" ]] && NAME="timelapse"
else
  [[ -n "$CAMERA" && -n "$DATE" ]] || die "Provide --input-dir or both --camera and --date"
  RENDER_ARGS+=(--camera "$CAMERA" --date "$DATE" --captures-dir "$CAPTURES_DIR")
  [[ -z "$NAME" ]] && NAME="${CAMERA}_${DATE}"
fi

MASTER_OUT="videos/${NAME}.mp4"
SMALL_OUT="videos/${NAME}_small.mp4"

echo "==> Rendering master: ${MASTER_OUT}"
python3 render_timelapse.py "${RENDER_ARGS[@]}" --fps "$FPS" --crf "$CRF_MASTER" --output "$MASTER_OUT"

echo "==> Transcoding share file: ${SMALL_OUT}"
TRANSCODE_ARGS=(--input "$MASTER_OUT" --output "$SMALL_OUT" --codec "$CODEC_SMALL" --crf "$CRF_SMALL" --preset "$PRESET_SMALL")
if [[ "${MAX_WIDTH_SMALL}" != "0" ]]; then
  TRANSCODE_ARGS+=(--max-width "$MAX_WIDTH_SMALL")
fi
python3 transcode_video.py "${TRANSCODE_ARGS[@]}"

echo "==> Done"
ls -lh "$MASTER_OUT" "$SMALL_OUT"

