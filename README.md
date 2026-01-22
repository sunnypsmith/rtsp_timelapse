## 🌨️ RTSP Timelapse

Capture images from CCTV cameras (HTTP snapshot **or** RTSP) and turn them into a timelapse MP4. Great for storms, construction progress, “is my driveway getting buried?” situations, etc.

### ✨ Features

- 📸 **Multi-camera capture** (one frame per camera per interval)
- 🎥 **RTSP support** via `ffmpeg` (grabs a single frame per interval)
- 🌐 **HTTP snapshot support** via `requests`
- 🕒 **Overlays**: timestamp (bottom-right) + optional location label (bottom-left)
- 🗂️ **Organized output** by camera + date folder
- 🎬 **Render** frames to MP4 + 📦 **transcode** to a smaller “share” file

### 🔒 Security

`config.yaml` can contain usernames/passwords. It is **gitignored** by default—use `config.example.yaml` as a template and keep secrets local.

### ✅ Requirements

- Python 3.8+
- `ffmpeg` (required for RTSP cameras)

Install ffmpeg on Ubuntu/Debian:

```bash
sudo apt-get update && sudo apt-get install -y ffmpeg
```

### 🧰 Install Python deps

If you have `venv` support:

```bash
cd rtsp_timelapse
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

If `venv` fails (common on minimal installs), enable it:

```bash
sudo apt-get update && sudo apt-get install -y python3-venv
```

Or install to your user site-packages:

```bash
python3 -m pip install --user -r requirements.txt
```

### ⚙️ Configure

Create your private config (gitignored):

```bash
cp config.example.yaml config.yaml
nano config.yaml
```

Output layout:
`captures/<camera>/<YYYY-MM-DD>/<YYYYMMDD_HHMMSS>.jpg`

### 🚀 Capture frames

One-shot test (recommended first):

```bash
python3 capture_timelapse.py --config config.yaml --once
```

Run continuously every `interval_seconds`:

```bash
python3 capture_timelapse.py --config config.yaml
```

Run for a fixed duration (example: 6 hours):

```bash
python3 capture_timelapse.py --config config.yaml --duration-seconds $((6*60*60))
```

### 🏷️ Timestamp + location overlays

Enable overlays in `config.yaml`:

```yaml
timestamp_overlay: true
timestamp_format: "%a %m-%d-%Y %H:%M %Z"
timestamp_font_size: 28
timestamp_margin_px: 16

location_overlay: true
location_text: "Lynchburg, Virginia"
```

### 🎞️ Render MP4 (master)

Render one folder of frames into an MP4 (writes to `videos/` by default):

```bash
python3 render_timelapse.py --input-dir "captures/snowstorm_cam/2026-01-21" --fps 30
```

### 📦 Transcode a smaller “share” MP4 (keep original)

Keep `videos/<name>.mp4` as the master, then generate a smaller copy:

```bash
python3 transcode_video.py --input videos/timelapse.mp4 --output videos/timelapse_small.mp4 --crf 28 --preset slow
```

Even smaller (downscale to 1080p width):

```bash
python3 transcode_video.py --input videos/timelapse.mp4 --output videos/timelapse_1080p.mp4 --max-width 1920 --crf 28 --preset slow
```

### 🧪 One command: render + transcode

Use the wrapper script (master + share file):

```bash
./make_timelapse.sh --input-dir "captures/snowstorm_cam/2026-01-21" --name snowstorm_2026-01-21
```

### 🧯 Troubleshooting

- **Permission denied writing to `captures/...`**: fix ownership (especially if a prior run used `sudo`):

```bash
sudo chown -R "$(id -un)":"$(id -gn)" ./captures
```

- **RTSP not working / unknown path**: use the probe helper:

```bash
export RTSP_PASSWORD='your_password_here'
python3 probe_rtsp_paths.py --host 10.1.0.11 --username timelapse
```
