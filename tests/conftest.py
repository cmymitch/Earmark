import io
import time
import wave

import numpy as np
import pytest
from fastapi.testclient import TestClient

from earmark.app import create_app


class FakeModels:
    """Pretends every model is already installed."""

    def __init__(self, root):
        self.root = root

    def recommended(self):
        return "small"

    def ensure(self, name):
        return self.root / name

    def path(self, name):
        return self.root / name

    def progress(self, name):
        return None

    def list(self):
        return []


class FakeWhisper:
    """Stands in for the model, so tests need no download."""

    def __init__(self):
        self.calls = []
        self.fail = None

    def segments(self, path, **options):
        self.calls.append(options)
        assert path.exists()
        if self.fail:
            raise RuntimeError(self.fail)
        yield 0.0, 1.0, "Routers share link state."
        yield 1.0, 2.0, "OSPF uses 100% of <b>areas</b>."


@pytest.fixture
def whisper():
    return FakeWhisper()


@pytest.fixture
def client(tmp_path, whisper):
    with TestClient(create_app(tmp_path, whisper, FakeModels(tmp_path)), base_url="http://127.0.0.1:8756") as c:
        yield c


def tone(seconds=3.0, rate=16000) -> bytes:
    samples = np.sin(np.arange(int(seconds * rate)) * 2 * np.pi * 440 / rate) * 12000
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(rate)
        f.writeframes(samples.astype("<i2").tobytes())
    return out.getvalue()


@pytest.fixture
def new(client):
    def make(**fields):
        return client.post("/api/sessions", json={"title": "Lecture", **fields}).json()["id"]
    return make


@pytest.fixture
def settle(client):
    def wait(session_id, timeout=20):
        end = time.time() + timeout
        while time.time() < end:
            s = client.get(f"/api/sessions/{session_id}").json()
            if s["status"] == "error" or s["t_status"] in ("done", "error"):
                return s
            time.sleep(0.05)
        raise AssertionError(f"still {s['status']}/{s['t_status']}")
    return wait
