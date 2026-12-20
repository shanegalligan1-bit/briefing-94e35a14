#!/usr/bin/env python3
"""Re-voice daily briefing episodes with Kokoro TTS (runs in GitHub Actions).

Usage: python tools/kokoro_render.py pipeline/scripts/2026-10-08.txt [...]

For each script: renders Kokoro audio, overwrites 94e35a148cb16749/episodes/<date>.mp3,
updates that episode's size_bytes / duration / voice in episodes_manifest.json, then
rebuilds feed.xml with generate_feed.py. The espeak-ng episode published by the
daily cloud task stays untouched if anything here fails.

Captions: while rendering, the start/end time of every sentence is recorded and written
to 94e35a148cb16749/transcripts/<date>.vtt (WebVTT). The manifest entry gets a
"transcript" field, which generate_feed.py turns into a <podcast:transcript> tag so
podcast apps can show read-along captions. A caption failure never blocks the audio.
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

import numpy as np
import soundfile as sf
from kokoro import KPipeline

VOICE = os.environ.get("KOKORO_VOICE", "af_heart")
SPEED = float(os.environ.get("KOKORO_SPEED", "1.0"))
FEED_DIR = Path(os.environ.get("FEED_DIR", "94e35a148cb16749"))
BASE_URL = os.environ.get(
    "FEED_BASE_URL",
    "https://shanegalligan1-bit.github.io/briefing-94e35a14/94e35a148cb16749",
)
SR = 24000
PAUSE = np.zeros(int(SR * 0.6), dtype=np.float32)

_pipe = None


def pipeline():
    global _pipe
    if _pipe is None:
        _pipe = KPipeline(lang_code=VOICE[0])  # 'a' US English, 'b' British
    return _pipe


_SENT_END = re.compile(r"(?<=[.!?])[\"'\u201d\u2019)\]]*\s+")
_CLAUSE = re.compile(r"(?<=[,;:\u2014])\s+")
MAX_CUE_CHARS = 110


def split_cues(text: str):
    """Split a chunk of narration into caption-sized pieces (sentences, then clauses)."""
    out = []
    for sent in [t.strip() for t in _SENT_END.split(text) if t and t.strip()]:
        if len(sent) <= MAX_CUE_CHARS:
            out.append(sent)
            continue
        cur = ""
        for part in [t for t in _CLAUSE.split(sent) if t]:
            if cur and len(cur) + 1 + len(part) > MAX_CUE_CHARS:
                out.append(cur)
                cur = part
            else:
                cur = f"{cur} {part}".strip()
        if cur:
            out.append(cur)
    # A clause with no punctuation can still be long: break it between words.
    final = []
    for piece in out:
        while len(piece) > MAX_CUE_CHARS:
            cut = piece.rfind(" ", 0, MAX_CUE_CHARS)
            if cut <= 0:
                break
            final.append(piece[:cut])
            piece = piece[cut + 1:]
        final.append(piece)
    return final


def cues_for_chunk(text: str, start: float, dur: float):
    """Spread one rendered chunk's duration over its sentences, by length."""
    pieces = split_cues(" ".join(str(text).split()))
    total = sum(len(p) for p in pieces)
    if not pieces or total == 0 or dur <= 0:
        return []
    cues, t = [], start
    for piece in pieces:
        d = dur * len(piece) / total
        cues.append((t, t + d, piece))
        t += d
    return cues


def _ts(secs: float) -> str:
    ms = int(round(max(secs, 0) * 1000))
    return f"{ms // 3600000:02d}:{ms // 60000 % 60:02d}:{ms // 1000 % 60:02d}.{ms % 1000:03d}"


def write_vtt(cues, path: Path) -> None:
    lines = ["WEBVTT", ""]
    for i, (a, b, text) in enumerate(cues, 1):
        text = text.replace("-->", "\u2192").replace("&", "&amp;").replace("<", "&lt;")
        lines += [str(i), f"{_ts(a)} --> {_ts(b)}", text, ""]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines), encoding="utf-8")


def render(text: str, out_mp3: Path):
    """Render the episode; returns caption cues [(start_s, end_s, text), ...]."""
    chunks, cues, pos = [], [], 0
    for para in [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]:
        for graphemes, _, audio in pipeline()(para, voice=VOICE, speed=SPEED):
            if audio is None:
                continue
            arr = np.asarray(audio, dtype=np.float32)
            try:
                cues += cues_for_chunk(graphemes, pos / SR, len(arr) / SR)
            except Exception as exc:  # captions must never break the audio
                print(f"caption timing skipped for a chunk: {exc}")
            chunks.append(arr)
            pos += len(arr)
        chunks.append(PAUSE)
        pos += len(PAUSE)
    if not chunks:
        raise RuntimeError("Kokoro produced no audio")
    with tempfile.TemporaryDirectory() as td:
        wav = Path(td) / "ep.wav"
        mp3 = Path(td) / "ep.mp3"
        sf.write(wav, np.concatenate(chunks), SR)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav),
                        "-ac", "1", "-b:a", "64k", str(mp3)], check=True)
        out_mp3.write_bytes(mp3.read_bytes())
    return cues


def duration_mmss(mp3: Path) -> str:
    secs = float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=nw=1:nk=1", str(mp3)]).decode().strip())
    s = int(round(secs))
    return f"{s // 60:02d}:{s % 60:02d}"


def update_manifest(date: str, mp3: Path, transcript: str = "") -> bool:
    path = FEED_DIR / "episodes_manifest.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    entries = data if isinstance(data, list) else data.get("episodes", [])
    hit = None
    for e in entries:
        if str(e.get("filename", "")).endswith(mp3.name) or e.get("date") == date:
            hit = e
    if hit is None:
        print(f"manifest: no entry for {date}; audio replaced but feed not touched")
        return False
    hit["size_bytes"] = mp3.stat().st_size
    hit["duration"] = duration_mmss(mp3)
    hit["voice"] = f"kokoro-{VOICE}"
    if transcript:
        hit["transcript"] = transcript
    else:
        hit.pop("transcript", None)  # never leave captions timed for older audio
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    print(f"manifest: {date} -> {hit['size_bytes']} bytes, {hit['duration']}")
    return True


def main(paths):
    changed = False
    for p in paths:
        txt = Path(p)
        if txt.suffix != ".txt" or not txt.exists():
            continue
        date = txt.stem
        mp3 = FEED_DIR / "episodes" / f"{date}.mp3"
        if not mp3.exists():
            print(f"skip {date}: {mp3} not published yet")
            continue
        print(f"Rendering {txt} with Kokoro voice {VOICE}")
        cues = render(txt.read_text(encoding="utf-8"), mp3)
        vtt = FEED_DIR / "transcripts" / f"{date}.vtt"
        transcript = ""
        try:
            if cues:
                write_vtt(cues, vtt)
                transcript = f"transcripts/{vtt.name}"
                print(f"captions: {len(cues)} cues -> {vtt}")
        except Exception as exc:
            print(f"captions not written for {date}: {exc}")
        if not transcript and vtt.exists():
            vtt.unlink()
        changed |= update_manifest(date, mp3, transcript)
    if changed:
        subprocess.run([sys.executable, "generate_feed.py", BASE_URL], cwd=FEED_DIR, check=True)
        print("feed.xml rebuilt")


if __name__ == "__main__":
    main(sys.argv[1:])
