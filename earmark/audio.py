"""Turn any recording into one seekable file, plus the waveform for the timeline.

Browser recordings arrive as WebM with no length and no seek index, so every
source is re-encoded to mono Opus. PyAV bundles the FFmpeg libraries, which
means nobody has to install ffmpeg themselves.
"""

import json
import os
from pathlib import Path

import av
import numpy as np

RATE = 48_000
WINDOW = RATE // 10  # one waveform reading per 100 ms
MAX_PEAKS = 1600


class AudioError(Exception):
    """A problem with the file that is worth showing to the user."""


def convert(source: Path, target: Path, peaks_path: Path) -> float:
    """Write `target` (WebM/Opus) and `peaks_path`; return the length in seconds."""
    partial = target.with_suffix(".part")
    windows: list[float] = []
    pending = np.zeros(0, dtype=np.float32)
    samples = 0
    try:
        with av.open(str(source)) as reader:
            if not reader.streams.audio:
                raise AudioError("This file has no audio in it.")
            with av.open(str(partial), "w", format="webm") as writer:
                out = writer.add_stream("libopus", rate=RATE)
                out.codec_context.layout = "mono"
                out.codec_context.bit_rate = 48_000
                resampler = av.AudioResampler(format="flt", layout="mono", rate=RATE)
                for frame in _frames(reader, resampler):
                    frame.pts = samples
                    frame.time_base = out.time_base = av_fraction(RATE)
                    samples += frame.samples
                    pending = np.concatenate([pending, frame.to_ndarray().reshape(-1)])
                    full = len(pending) // WINDOW
                    if full:
                        block = pending[: full * WINDOW].reshape(full, WINDOW)
                        windows.extend(np.abs(block).max(axis=1).tolist())
                        pending = pending[full * WINDOW :]
                    writer.mux(out.encode(frame))
                if samples:
                    writer.mux(out.encode(None))
        if not samples:
            raise AudioError("No sound could be read from this recording.")
    except av.FFmpegError as exc:
        partial.unlink(missing_ok=True)
        raise AudioError("This file isn't an audio or video format Earmark can read.") from exc
    except AudioError:
        partial.unlink(missing_ok=True)
        raise
    if len(pending):
        windows.append(float(np.abs(pending).max()))
    os.replace(partial, target)
    peaks_path.write_text(json.dumps(shrink(windows)))
    return samples / RATE


def load_speech(source: Path) -> np.ndarray:
    """Read a whole recording as Whisper wants it: 16 kHz mono samples.

    faster-whisper can open files itself, but its reader breaks with newer PyAV
    versions, so Earmark hands it the samples instead.
    """
    with av.open(str(source)) as reader:
        resampler = av.AudioResampler(format="flt", layout="mono", rate=16_000)
        parts = [frame.to_ndarray().reshape(-1) for frame in _frames(reader, resampler)]
    return np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)


def av_fraction(rate: int):
    from fractions import Fraction

    return Fraction(1, rate)


def _frames(reader, resampler):
    decoded = False
    try:
        for frame in reader.decode(reader.streams.audio[0]):
            decoded = True
            frame.pts = None
            yield from resampler.resample(frame)
    except av.FFmpegError:
        # A recording cut off by a crash ends mid-packet: keep what came before it.
        if not decoded:
            raise
    if decoded:
        yield from resampler.resample(None)


def shrink(windows: list[float]) -> list[float]:
    """Reduce to at most MAX_PEAKS values, scaled so the loudest moment is 1."""
    values = np.asarray(windows, dtype=np.float32)
    if len(values) > MAX_PEAKS:
        values = np.array([part.max() for part in np.array_split(values, MAX_PEAKS)])
    top = float(values.max()) if len(values) else 0.0
    if top > 0:
        values = values / top
    return [round(float(v), 3) for v in values]
