"""The Whisper side: load a model once, then stream segments out of it."""

import ctypes
import functools
import logging
import sys

from .audio import load_speech

log = logging.getLogger(__name__)

DEVICES = ("auto", "cpu", "cuda")


@functools.lru_cache(maxsize=1)
def gpu_ready() -> bool:
    """Whether there is an Nvidia card and the CUDA library needed to use it."""
    try:
        import ctranslate2

        if ctranslate2.get_cuda_device_count() == 0:
            return False
        ctypes.CDLL("cublas64_12.dll" if sys.platform == "win32" else "libcublas.so.12")
        return True
    except Exception:
        return False


class Whisper:
    """Keeps one model in memory. Used from a single worker thread."""

    def __init__(self):
        self._key = None
        self._model = None

    def _load(self, folder: str, device: str):
        if self._key != (folder, device):
            from faster_whisper import WhisperModel  # slow import, so only when needed

            self._model = None  # free the old model before loading the next one
            self._key = None
            compute = "int8_float16" if device == "cuda" else "int8"
            self._model = WhisperModel(folder, device=device, compute_type=compute)
            self._key = (folder, device)
        return self._model

    def segments(self, path, *, model: str, language: str, device: str, terms: str):
        """Yield (start, end, text) using the model in the folder `model`.

        In auto mode a GPU that can't run falls back to the CPU.
        """
        if device == "auto":
            attempts = ["cuda", "cpu"] if gpu_ready() else ["cpu"]
        else:
            attempts = [device]
        samples = load_speech(path)
        for attempt in attempts:
            started = False
            try:
                found, _info = self._load(model, attempt).transcribe(
                    samples,
                    language=language or None,
                    beam_size=5,
                    vad_filter=True,
                    # Whisper can get stuck repeating itself over long lectures. Not feeding
                    # it its own output avoids that, and hotwords still reach every window.
                    condition_on_previous_text=False,
                    hotwords=terms.strip() or None,
                )
                for segment in found:
                    started = True
                    text = segment.text.strip()
                    if text:
                        yield float(segment.start), float(segment.end), text
                return
            except Exception:
                # Missing CUDA libraries only show up at the first segment.
                if started or attempt == attempts[-1]:
                    raise
                log.warning("Whisper could not run on the GPU, using the CPU instead", exc_info=True)
                self._key = self._model = None
