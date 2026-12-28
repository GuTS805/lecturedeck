"""ffmpeg work: compress a recording, split a long one, cut a clip for a card."""
import subprocess

MIN_CLIP, MAX_CLIP = 10.0, 25.0     # a quote has at most 40 words, which take about 20 seconds


def _run(args):
    r = subprocess.run(args, capture_output=True, text=True, errors="replace", stdin=subprocess.DEVNULL)
    if r.returncode:
        raise RuntimeError(f"{args[0]} failed: {r.stderr.strip()[-400:]}")
    return r.stdout


def _ffmpeg(*args):
    _run(["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", *map(str, args)])


def duration(path):
    return float(_run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                       "-of", "default=nw=1:nk=1", str(path)]).strip())


def compress(src, dest, limit=None):
    """Mono 16 kHz Opus at 32 kbps: about 14 MB an hour. Stops after `limit` seconds."""
    tmp = dest.with_name("tmp-" + dest.name)
    _ffmpeg("-i", src, "-vn", "-map", "0:a:0", "-ac", 1, "-ar", 16000, "-c:a", "libopus", "-b:a", "32k",
            *(["-t", f"{limit:.0f}"] if limit else []), tmp)
    tmp.replace(dest)


def cut(src, dest, start, length):
    _ffmpeg("-ss", f"{start:.3f}", "-i", src, "-t", f"{length:.3f}", "-c:a", "libopus", "-b:a", "32k", dest)


def clip_window(start, end, total):
    """The quote with a second around it, at least 10 seconds, kept inside the recording."""
    a, b = start - 1.0, end + 1.0
    if b - a < MIN_CLIP:
        pad = (MIN_CLIP - (b - a)) / 2
        a, b = a - pad, b + pad
    b = min(b, a + MAX_CLIP)
    if a < 0:
        a, b = 0.0, b - a
    if b > total:
        a, b = max(0.0, a - (b - total)), total
    return a, b


def clip(src, dest, start, end, total):
    """MP3, because every Anki client plays it."""
    a, b = clip_window(start, end, total)
    _ffmpeg("-ss", f"{a:.3f}", "-i", src, "-t", f"{b - a:.3f}", "-ac", 1, "-ar", 22050,
            "-c:a", "libmp3lame", "-b:a", "48k", dest)


def speech_seconds(path):
    """Length of a file that must have a sound track. Raises when it has none."""
    kind = _run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type",
                 "-of", "default=nw=1:nk=1", str(path)]).strip()
    if not kind.startswith("audio"):
        raise RuntimeError("no sound track")
    try:
        return duration(path)
    except ValueError:      # recordings made in a browser often have no length in the header
        out = _run(["ffmpeg", "-hide_banner", "-nostats", "-loglevel", "error", "-progress", "-", "-i", str(path),
                    "-vn", "-f", "null", "-"])
        return int([x for x in out.splitlines() if x.startswith("out_time_us=")][-1].split("=")[1]) / 1e6
