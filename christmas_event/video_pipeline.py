"""360-degree video probing, Ambisonics WAV extraction, and web MP4 preparation."""

from dataclasses import dataclass
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import re
import subprocess
import sys
from typing import Callable, Dict, List, Optional, Tuple

from config import (
    AUDIO_SAMPLE_RATE,
    SUPPORTED_VIDEO_EXTENSIONS,
    StereoLayout,
    VIDEO_CACHE_DIR,
    VIDEO_MAX_WEB_WIDTH,
)


FFMPEG_BIN = "ffmpeg"
FFPROBE_BIN = "ffprobe"
WEB_TRANSCODE_MAX_WIDTH = 3840
WEB_TRANSCODE_BITRATE = "18M"
WEB_TRANSCODE_CRF = "20"
DEFAULT_FPS = 30.0
BYTES_PER_MB = 1024.0 * 1024.0
SQUARE_RATIO_LOW = 0.85
SQUARE_RATIO_HIGH = 1.15
SIDE_BY_SIDE_RATIO_MIN = 3.5
MIN_AMBISONIC_CHANNELS = 4
EXCLUDED_PREFIX = "output_proj_"
EXCLUDED_SUBSTR = "_output_proj_"
VIDEO_URL_PREFIX = "/video_cache/"
COPY_COMPATIBLE_CODECS: Tuple[str, ...] = ("h264", "hevc")


@dataclass(frozen=True)
class VideoProbeResult:
    """Stream metadata extracted via ffprobe from a 360 video source."""

    source_path: Path
    width: int
    height: int
    duration_sec: float
    fps: float
    video_codec: str
    pix_fmt: str
    stereo_layout: StereoLayout
    audio_stream_index: Optional[int]
    audio_channels: int
    audio_sample_rate: int
    audio_codec: str
    audio_channel_layout: str
    ambisonic_order: int


@dataclass(frozen=True)
class PreparedVideoAsset:
    """Cached muted web MP4 and extracted Ambisonics WAV ready for live playback."""

    video_id: str
    title: str
    source_path: Path
    web_video_path: Path
    web_video_url: str
    wav_path: Optional[Path]
    width: int
    height: int
    duration_sec: float
    fps: float
    stereo_layout: StereoLayout
    audio_channels: int
    ambisonic_order: int

    def to_meta_dict(self) -> Dict[str, object]:
        """Serialize asset metadata for disk caching."""
        return {
            "video_id": self.video_id,
            "title": self.title,
            "source_path": str(self.source_path),
            "web_video_path": str(self.web_video_path),
            "web_video_url": self.web_video_url,
            "wav_path": str(self.wav_path) if self.wav_path else "",
            "width": self.width,
            "height": self.height,
            "duration_sec": self.duration_sec,
            "fps": self.fps,
            "stereo_layout": self.stereo_layout.value,
            "audio_channels": self.audio_channels,
            "ambisonic_order": self.ambisonic_order,
        }


def infer_ambisonic_order(channels: int) -> int:
    """Infer Ambisonic order from square ACN channel count, or 0 if non-Ambisonic."""
    if channels < MIN_AMBISONIC_CHANNELS:
        return 0
    root = round(math.sqrt(channels))
    if root * root != channels:
        return 0
    return max(0, root - 1)


def infer_stereo_layout(width: int, height: int) -> StereoLayout:
    """Detect monoscopic vs top-bottom / side-by-side stereo from aspect ratio."""
    if width <= 0 or height <= 0:
        return StereoLayout.MONO
    ratio = width / float(height)
    if SQUARE_RATIO_LOW <= ratio <= SQUARE_RATIO_HIGH:
        return StereoLayout.TOP_BOTTOM
    if ratio >= SIDE_BY_SIDE_RATIO_MIN:
        return StereoLayout.SIDE_BY_SIDE
    return StereoLayout.MONO


def _parse_fps(rate_text: str) -> float:
    """Parse ffprobe r_frame_rate strings like '30000/1001' cleanly."""
    if not rate_text or rate_text == "0/0":
        return DEFAULT_FPS
    try:
        fps = float(Fraction(rate_text))
    except (ValueError, ZeroDivisionError):
        return DEFAULT_FPS
    return fps if fps > 0.0 else DEFAULT_FPS


def _pick_best_audio_stream(streams: List[Dict]) -> Optional[Dict]:
    """Select the audio stream most likely to carry Ambisonics (preferring >=4 ch)."""
    audio_streams = [st for st in streams if st.get("codec_type") == "audio"]
    if not audio_streams:
        return None

    def score(stream: Dict) -> Tuple[int, int]:
        ch = int(stream.get("channels") or 0)
        is_ambi = 1 if infer_ambisonic_order(ch) > 0 else 0
        return (is_ambi, ch)

    return max(audio_streams, key=score)


def probe_video_file(source_path: Path) -> VideoProbeResult:
    """Run ffprobe to inspect video geometry, duration, and Ambisonic audio tracks."""
    if not source_path.exists():
        raise FileNotFoundError(f"Video file not found: {source_path}")

    cmd = [
        FFPROBE_BIN,
        "-v",
        "error",
        "-show_entries",
        (
            "format=duration:"
            "stream=index,codec_type,codec_name,width,height,"
            "channels,channel_layout,sample_rate,pix_fmt,r_frame_rate"
        ),
        "-of",
        "json",
        str(source_path),
    ]
    raw_out = subprocess.check_output(cmd, text=True, stderr=subprocess.PIPE)
    data = json.loads(raw_out)
    streams = data.get("streams") or []

    video_stream = next(
        (st for st in streams if st.get("codec_type") == "video"),
        None,
    )
    if video_stream is None:
        raise ValueError(f"No video stream found in {source_path.name}")

    width = int(video_stream.get("width") or 0)
    height = int(video_stream.get("height") or 0)
    duration_raw = (data.get("format") or {}).get("duration") or "0"
    duration_sec = max(0.0, float(duration_raw))
    fps = _parse_fps(str(video_stream.get("r_frame_rate") or ""))
    video_codec = str(video_stream.get("codec_name") or "").lower()
    pix_fmt = str(video_stream.get("pix_fmt") or "").lower()

    audio_stream = _pick_best_audio_stream(streams)
    if audio_stream is not None:
        audio_idx: Optional[int] = int(audio_stream["index"])
        audio_ch = int(audio_stream.get("channels") or 0)
        audio_sr = int(audio_stream.get("sample_rate") or AUDIO_SAMPLE_RATE)
        audio_codec = str(audio_stream.get("codec_name") or "").lower()
        audio_layout = str(audio_stream.get("channel_layout") or "").lower()
    else:
        audio_idx = None
        audio_ch = 0
        audio_sr = 0
        audio_codec = ""
        audio_layout = ""

    return VideoProbeResult(
        source_path=source_path.resolve(),
        width=width,
        height=height,
        duration_sec=duration_sec,
        fps=fps,
        video_codec=video_codec,
        pix_fmt=pix_fmt,
        stereo_layout=infer_stereo_layout(width, height),
        audio_stream_index=audio_idx,
        audio_channels=audio_ch,
        audio_sample_rate=audio_sr,
        audio_codec=audio_codec,
        audio_channel_layout=audio_layout,
        ambisonic_order=infer_ambisonic_order(audio_ch),
    )


def _run_ffmpeg(cmd: List[str]) -> Tuple[bool, str]:
    """Execute an ffmpeg command and return (succeeded, stderr_tail)."""
    proc = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
    if proc.returncode == 0:
        return True, ""
    return False, (proc.stderr or "")[-600:]


def _extract_ambisonic_wav(probe: VideoProbeResult, wav_out: Path) -> None:
    """Extract the selected audio track as uncompressed 48 kHz 24-bit PCM RF64 WAV."""
    if probe.audio_stream_index is None or probe.audio_channels <= 0:
        return

    pre_input_args: List[str] = []
    # Work around FFmpeg rejecting 'ambisonic 1' input layout on 4-channel FOA MOVs.
    if (
        probe.audio_channel_layout.startswith("ambisonic")
        and probe.audio_channels == MIN_AMBISONIC_CHANNELS
    ):
        pre_input_args = ["-channel_layout", "4.0"]

    primary_cmd = [
        FFMPEG_BIN,
        "-y",
        "-v",
        "error",
        *pre_input_args,
        "-i",
        str(probe.source_path),
        "-map",
        f"0:{probe.audio_stream_index}",
        "-vn",
        "-c:a",
        "pcm_s24le",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-rf64",
        "auto",
        str(wav_out),
    ]
    ok, err = _run_ffmpeg(primary_cmd)
    if ok:
        return

    # Fallback retry for exotic multi-channel layouts where FFmpeg guesses incorrectly.
    fallback_cmd = [
        FFMPEG_BIN,
        "-y",
        "-v",
        "error",
        "-guess_layout_max",
        "0",
        "-i",
        str(probe.source_path),
        "-map",
        f"0:{probe.audio_stream_index}",
        "-vn",
        "-ac",
        str(probe.audio_channels),
        "-c:a",
        "pcm_s24le",
        "-ar",
        str(AUDIO_SAMPLE_RATE),
        "-rf64",
        "auto",
        str(wav_out),
    ]
    ok_fb, err_fb = _run_ffmpeg(fallback_cmd)
    if not ok_fb:
        raise RuntimeError(
            f"Failed to extract Ambisonics WAV ({probe.audio_channels} ch): {err_fb or err}"
        )


def _prepare_web_video(probe: VideoProbeResult, mp4_out: Path) -> None:
    """Create a muted fast-start MP4 suitable for WebGL2 video texture upload."""
    can_stream_copy = (
        probe.video_codec in COPY_COMPATIBLE_CODECS
        and probe.pix_fmt == "yuv420p"
        and probe.width <= VIDEO_MAX_WEB_WIDTH
    )
    if can_stream_copy:
        copy_cmd = [
            FFMPEG_BIN,
            "-y",
            "-v",
            "error",
            "-i",
            str(probe.source_path),
            "-map",
            "0:v:0",
            "-an",
            "-c:v",
            "copy",
            "-movflags",
            "+faststart",
            str(mp4_out),
        ]
        ok, _ = _run_ffmpeg(copy_cmd)
        if ok:
            return

    scale_filter = f"scale='min({WEB_TRANSCODE_MAX_WIDTH},iw)':-2"
    base_args = [
        FFMPEG_BIN,
        "-y",
        "-v",
        "error",
        "-i",
        str(probe.source_path),
        "-map",
        "0:v:0",
        "-an",
        "-vf",
        scale_filter,
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
    ]

    if sys.platform == "darwin":
        vt_cmd = [*base_args, "-c:v", "h264_videotoolbox", "-b:v", WEB_TRANSCODE_BITRATE, str(mp4_out)]
        ok_vt, _ = _run_ffmpeg(vt_cmd)
        if ok_vt:
            return

    x264_cmd = [
        *base_args,
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        WEB_TRANSCODE_CRF,
        str(mp4_out),
    ]
    ok_x264, err_x264 = _run_ffmpeg(x264_cmd)
    if not ok_x264:
        raise RuntimeError(f"Failed to prepare web MP4: {err_x264}")


def _compute_video_id(source_path: Path) -> str:
    """Compute a deterministic cache key incorporating path, size, and mtime."""
    resolved = source_path.resolve()
    stat = resolved.stat()
    fingerprint = f"{resolved}|{stat.st_size}|{int(stat.st_mtime)}".encode("utf-8")
    digest = hashlib.sha1(fingerprint).hexdigest()[:10]
    safe_stem = re.sub(r"[^A-Za-z0-9._-]+", "_", source_path.stem).strip("_")[:48]
    if not safe_stem:
        safe_stem = "video"
    return f"{safe_stem}_{digest}"


def _try_load_cached_asset(
    video_id: str, cache_dir: Path
) -> Optional[PreparedVideoAsset]:
    """Return cached PreparedVideoAsset if metadata and output files are intact."""
    meta_path = cache_dir / f"{video_id}_meta.json"
    if not meta_path.exists():
        return None

    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        web_video_path = Path(meta["web_video_path"])
        wav_raw = str(meta.get("wav_path") or "")
        wav_path = Path(wav_raw) if wav_raw else None
        audio_channels = int(meta.get("audio_channels") or 0)

        if not web_video_path.exists():
            return None
        if audio_channels > 0 and (wav_path is None or not wav_path.exists()):
            return None

        return PreparedVideoAsset(
            video_id=str(meta["video_id"]),
            title=str(meta["title"]),
            source_path=Path(meta["source_path"]),
            web_video_path=web_video_path,
            web_video_url=str(meta["web_video_url"]),
            wav_path=wav_path,
            width=int(meta["width"]),
            height=int(meta["height"]),
            duration_sec=float(meta["duration_sec"]),
            fps=float(meta["fps"]),
            stereo_layout=StereoLayout(meta["stereo_layout"]),
            audio_channels=audio_channels,
            ambisonic_order=int(meta["ambisonic_order"]),
        )
    except (KeyError, ValueError, TypeError, json.JSONDecodeError, OSError):
        return None


def prepare_video_asset(
    source_path: Path,
    cache_dir: Path = VIDEO_CACHE_DIR,
    on_status: Optional[Callable[[str], None]] = None,
) -> PreparedVideoAsset:
    """Probe, extract Ambisonics WAV, and prepare a muted web MP4 (with disk caching)."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    resolved = source_path.resolve()
    video_id = _compute_video_id(resolved)

    cached = _try_load_cached_asset(video_id, cache_dir)
    if cached is not None:
        if on_status:
            on_status(f"Loaded cached media for {resolved.name}")
        return cached

    if on_status:
        on_status(f"Probing {resolved.name} with ffprobe...")
    probe = probe_video_file(resolved)

    wav_path: Optional[Path] = None
    if probe.audio_stream_index is not None and probe.audio_channels > 0:
        wav_path = cache_dir / f"{video_id}_ambix_{probe.audio_channels}ch.wav"
        if on_status:
            order_label = (
                f"{probe.ambisonic_order}OA"
                if probe.ambisonic_order > 0
                else f"{probe.audio_channels}ch"
            )
            on_status(f"Extracting {order_label} 48 kHz 24-bit WAV from {resolved.name}...")
        _extract_ambisonic_wav(probe, wav_path)

    mp4_name = f"{video_id}_video.mp4"
    mp4_path = cache_dir / mp4_name
    if on_status:
        on_status(f"Preparing web-ready muted MP4 for {resolved.name}...")
    _prepare_web_video(probe, mp4_path)

    asset = PreparedVideoAsset(
        video_id=video_id,
        title=resolved.name,
        source_path=resolved,
        web_video_path=mp4_path,
        web_video_url=f"{VIDEO_URL_PREFIX}{mp4_name}",
        wav_path=wav_path,
        width=probe.width,
        height=probe.height,
        duration_sec=probe.duration_sec,
        fps=probe.fps,
        stereo_layout=probe.stereo_layout,
        audio_channels=probe.audio_channels,
        ambisonic_order=probe.ambisonic_order,
    )
    meta_path = cache_dir / f"{video_id}_meta.json"
    meta_path.write_text(json.dumps(asset.to_meta_dict(), indent=2), encoding="utf-8")
    return asset


def _is_candidate_source_video(file_path: Path) -> bool:
    """Exclude non-video, AppleDouble, and pre-rendered single-projector MP4 files."""
    name = file_path.name
    lower = name.lower()
    if name.startswith("._"):
        return False
    if file_path.suffix.lower() not in SUPPORTED_VIDEO_EXTENSIONS:
        return False
    if lower.startswith(EXCLUDED_PREFIX) or EXCLUDED_SUBSTR in lower:
        return False
    return file_path.is_file()


def discover_local_videos(
    workspace_root: Path,
    cache_dir: Path = VIDEO_CACHE_DIR,
) -> List[Dict[str, object]]:
    """List selectable 360-degree source videos in uploads and known workspace folders."""
    scan_dirs: List[Tuple[str, Path]] = [
        ("uploads", cache_dir / "uploads"),
        ("cor_de_natale_sources", workspace_root / "cor_de_natale_sources"),
        ("corde_vocali_jump_sources", workspace_root / "corde_vocali_jump_sources"),
        ("workspace", workspace_root),
    ]

    results: List[Dict[str, object]] = []
    seen_paths = set()

    for folder_label, folder_path in scan_dirs:
        try:
            if not folder_path.exists() or not folder_path.is_dir():
                continue
            entries = sorted(folder_path.iterdir(), key=lambda p: p.name.lower())
        except (PermissionError, OSError):
            continue

        for entry in entries:
            if not _is_candidate_source_video(entry):
                continue
            resolved = entry.resolve()
            if str(resolved) in seen_paths:
                continue
            seen_paths.add(str(resolved))

            try:
                size_mb = round(entry.stat().st_size / BYTES_PER_MB, 1)
                video_id = _compute_video_id(resolved)
                is_cached = (cache_dir / f"{video_id}_meta.json").exists()
            except OSError:
                continue

            results.append(
                {
                    "label": entry.name,
                    "path": str(resolved),
                    "folder": folder_label,
                    "size_mb": size_mb,
                    "cached": is_cached,
                }
            )

    return results
