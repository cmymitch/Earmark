import inspect
from types import SimpleNamespace

import faster_whisper
import pytest

from earmark import whisper
from earmark.whisper import Whisper

REAL = inspect.signature(faster_whisper.WhisperModel.transcribe)
INIT = inspect.signature(faster_whisper.WhisperModel.__init__)


def fake_model(monkeypatch, broken=()):
    loads = []

    class Model:
        def __init__(self, *args, **kwargs):
            INIT.bind(self, *args, **kwargs)  # fails if faster-whisper's options change
            self.device = kwargs["device"]
            loads.append((args[0], self.device))

        def transcribe(self, *args, **kwargs):
            REAL.bind(self, *args, **kwargs)

            def found():
                if self.device in broken:
                    raise RuntimeError("Library cublas64_12.dll is not found")
                yield SimpleNamespace(start=0, end=1, text=" Hello ")
                yield SimpleNamespace(start=1, end=2, text="  ")
            return found(), None

    monkeypatch.setattr(faster_whisper, "WhisperModel", Model)
    return loads


def run(w, device="auto"):
    return list(w.segments("a.webm", model="tiny", language="", device=device, terms=""))


def test_model_is_loaded_once_and_blank_text_skipped(monkeypatch):
    loads = fake_model(monkeypatch)
    monkeypatch.setattr(whisper, "gpu_ready", lambda: False)
    w = Whisper()
    assert run(w) == [(0.0, 1.0, "Hello")] == run(w)
    assert loads == [("tiny", "cpu")]


def test_broken_gpu_falls_back_only_in_auto(monkeypatch):
    loads = fake_model(monkeypatch, broken=("cuda",))
    monkeypatch.setattr(whisper, "gpu_ready", lambda: True)
    assert run(Whisper()) == [(0.0, 1.0, "Hello")]
    assert [d for _, d in loads] == ["cuda", "cpu"]
    with pytest.raises(RuntimeError, match="cublas"):
        run(Whisper(), "cuda")
