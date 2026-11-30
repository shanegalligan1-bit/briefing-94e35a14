#!/usr/bin/env python3
"""
Offline TTS for the daily briefing podcast.

Uses espeak-ng (fully offline, no network, no API key) rather than a hosted
TTS API — this pipeline runs in a sandboxed cloud workspace whose egress
policy only allows GitHub/pypi/npm, so no external TTS provider (Noiz,
ElevenLabs, OpenAI, Edge TTS, Google TTS) is reachable at runtime.

The sandbox's egress policy also blocks apt (it only allows GitHub/pypi/npm),
so a container that doesn't already have the `espeak-ng` system package
baked in can't `apt install` it either. To stay reliable regardless of what
the base image happens to include, this script tries the system `espeak-ng`
CLI first and, if that binary isn't on PATH, falls back to the `espeakng-loader`
PyPI package (installed on demand via pip, which *is* allowed), which bundles
a prebuilt libespeak-ng shared library and drives it directly via ctypes --
no system package manager involved either way.

Usage: python3 tts.py <script.txt> <output.mp3> [--voice en-us] [--speed 165] [--pitch 48]
"""
import argparse
import ctypes
import shutil
import subprocess
import sys
import tempfile
import os
import wave


def _synth_cli(text: str, wav_path: str, voice: str, speed: int, pitch: int) -> None:
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as tf:
        tf.write(text)
        txt_path = tf.name
    try:
        cmd = [
            "espeak-ng",
            "-v", voice,
            "-s", str(speed),
            "-p", str(pitch),
            "-g", "8",   # slight word gap for clarity
            "-f", txt_path,
            "-w", wav_path,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            print(proc.stderr, file=sys.stderr)
            sys.exit(1)
    finally:
        os.unlink(txt_path)


def _ensure_espeakng_loader():
    try:
        import espeakng_loader  # noqa: F401
    except ImportError:
        subprocess.run(
            [sys.executable, "-m", "pip", "install", "--break-system-packages", "-q", "espeakng-loader"],
            check=True,
        )
    import espeakng_loader
    return espeakng_loader


def _synth_ctypes(text: str, wav_path: str, voice: str, speed: int, pitch: int) -> None:
    """Fallback used when the espeak-ng CLI binary isn't installed: drives the
    espeak-ng shared library (from the espeakng-loader wheel) directly."""
    loader = _ensure_espeakng_loader()
    lib = ctypes.CDLL(loader.get_library_path())
    data_path = loader.get_data_path().encode()

    AUDIO_OUTPUT_SYNCHRONOUS = 2
    espeakCHARS_UTF8 = 1
    espeakRATE, espeakPITCH = 1, 3

    lib.espeak_Initialize.restype = ctypes.c_int
    sample_rate = lib.espeak_Initialize(AUDIO_OUTPUT_SYNCHRONOUS, 0, data_path, 0)
    if sample_rate <= 0:
        raise RuntimeError("espeak_Initialize failed")

    if lib.espeak_SetVoiceByName(voice.encode()) != 0:
        # Fall back to a bare language code (e.g. "en-us" -> "en") if the
        # exact voice name isn't registered under this data path.
        lib.espeak_SetVoiceByName(voice.split("-")[0].encode())

    lib.espeak_SetParameter(espeakRATE, speed, 0)
    lib.espeak_SetParameter(espeakPITCH, pitch, 0)

    samples = bytearray()
    callback_t = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.POINTER(ctypes.c_short), ctypes.c_int, ctypes.c_void_p)

    def _cb(wav, numsamples, _events):
        if numsamples > 0 and wav:
            samples.extend(ctypes.string_at(wav, numsamples * 2))
        return 0

    cb = callback_t(_cb)
    lib.espeak_SetSynthCallback(cb)

    # Synthesize paragraph by paragraph: keeps each call well within
    # espeak-ng's internal buffer limits for long scripts, and a blank line
    # (our section break) still lands as its own synth call.
    unique_id = ctypes.c_uint(0)
    paragraphs = [p.strip() for p in text.split("\n\n") if p.strip()] or [text]
    for para in paragraphs:
        payload = (para + "\n").encode("utf-8")
        ret = lib.espeak_Synth(payload, len(payload) + 1, 0, 0, 0, espeakCHARS_UTF8, ctypes.byref(unique_id), None)
        if ret != 0:
            print(f"espeak_Synth returned {ret} for a paragraph", file=sys.stderr)
            sys.exit(1)
        lib.espeak_Synchronize()

    lib.espeak_Terminate()

    if not samples:
        print("espeak-ng produced no audio samples", file=sys.stderr)
        sys.exit(1)

    with wave.open(wav_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(bytes(samples))


def synthesize(text: str, out_mp3: str, voice: str = "en-us", speed: int = 165, pitch: int = 48):
    with tempfile.TemporaryDirectory() as td:
        wav_path = os.path.join(td, "out.wav")

        if shutil.which("espeak-ng"):
            _synth_cli(text, wav_path, voice, speed, pitch)
        else:
            _synth_ctypes(text, wav_path, voice, speed, pitch)

        # Encode to mp3, normalize loudness a bit for consistency across episodes.
        ffmpeg_cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", wav_path,
            "-filter:a", "loudnorm=I=-16:TP=-1.5:LRA=11",
            "-codec:a", "libmp3lame", "-b:a", "128k", "-ar", "44100",
            out_mp3,
        ]
        proc2 = subprocess.run(ffmpeg_cmd, capture_output=True, text=True)
        if proc2.returncode != 0:
            print(proc2.stderr, file=sys.stderr)
            sys.exit(1)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("script_file")
    ap.add_argument("out_mp3")
    ap.add_argument("--voice", default="en-us")
    ap.add_argument("--speed", type=int, default=165)
    ap.add_argument("--pitch", type=int, default=48)
    args = ap.parse_args()

    with open(args.script_file) as f:
        text = f.read()

    synthesize(text, args.out_mp3, args.voice, args.speed, args.pitch)
    print(f"Wrote {args.out_mp3}")


if __name__ == "__main__":
    main()
