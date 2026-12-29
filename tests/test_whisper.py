import inspect
from types import SimpleNamespace

import faster_whisper
import numpy as np
import pytest
from conftest import tone
from tiny_model import build

from earmark import audio, whisper
from earmark.whisper import Whisper


def test_real_faster_whisper_end_to_end(tmp_path, monkeypatch):
    """No stand-ins: catches faster-whisper and its libraries falling out of step."""
    source, sound = tmp_path / "in.wav", tmp_path / "audio.webm"
    source.write_bytes(tone(4))
    audio.convert(source, sound, tmp_path / "peaks.json")

    # A plain tone isn't speech, so run the real speech detector but keep the sound anyway.
    detect = faster_whisper.transcribe.get_speech_timestamps
    checked = []

    def keep_everything(samples, *args, **kwargs):
        checked.append(detect(samples, *args, **kwargs))
        return [{"start": 0, "end": len(samples)}]

    monkeypatch.setattr(faster_whisper.transcribe, "get_speech_timestamps", keep_everything)
    folder = str(build(tmp_path / "model"))
    for language in ("en", ""):
        found = list(Whisper().segments(sound, model=folder, language=language, device="cpu", terms="OSPF, VyOS"))
        assert found and all(0 <= start <= end and text for start, end, text in found)
    assert len(checked) == 2


def test_load_speech_is_16khz_mono(tmp_path):
    (tmp_path / "a.wav").write_bytes(tone(2, rate=44100))
    samples = audio.load_speech(tmp_path / "a.wav")
    assert samples.dtype == np.float32 and samples.ndim == 1
    assert abs(len(samples) - 32000) < 50 and 0.2 < samples.max() < 0.5


REAL = inspect.signature(faster_whisper.WhisperModel.transcribe)
INIT = inspect.signature(faster_whisper.WhisperModel.__init__)


def fake_model(monkeypatch, broken=()):
    monkeypatch.setattr(whisper, "load_speech", lambda path: np.zeros(16000, np.float32))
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
