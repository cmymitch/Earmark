"""The Whisper side: load a model once, then stream segments out of it."""

import logging

log = logging.getLogger(__name__)

MODELS = ("tiny", "base", "small", "medium", "large-v3-turbo", "large-v3")
DEVICES = ("auto", "cpu", "cuda")


class Whisper:
    """Keeps one model in memory. Used from a single worker thread."""

    def __init__(self):
        self._key = None
        self._model = None

    def _load(self, name: str, device: str):
        if self._key != (name, device):
            from faster_whisper import WhisperModel  # slow import, so only when needed

            self._model = None  # free the old model before loading the next one
            self._key = None
            compute = "int8_float16" if device == "cuda" else "int8"
            self._model = WhisperModel(name, device=device, compute_type=compute)
            self._key = (name, device)
        return self._model

    @staticmethod
    def _has_gpu() -> bool:
        try:
            import ctranslate2

            return ctranslate2.get_cuda_device_count() > 0
        except Exception:
            return False

    def segments(self, path, *, model: str, language: str, device: str, terms: str):
        """Yield (start, end, text). In auto mode a GPU that can't run falls back to the CPU."""
        if device == "auto":
            attempts = ["cuda", "cpu"] if self._has_gpu() else ["cpu"]
        else:
            attempts = [device]
        for attempt in attempts:
            started = False
            try:
                found, _info = self._load(model, attempt).transcribe(
                    str(path),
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
