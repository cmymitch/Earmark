import hashlib
import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from faster_whisper.utils import _MODELS

from earmark import models as module
from earmark.models import CATALOG, ModelError, Models

WEIGHTS = bytes(range(256)) * 8000  # 2 MB
FILES = {"config.json": b"{}", "tokenizer.json": b"{}", "model.bin": WEIGHTS, "README.md": b"no"}


@pytest.fixture
def hub():
    """A small copy of the model site that can misbehave."""

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            server = self.server
            server.asked.append((self.path, self.headers.get("Range")))
            if server.status:
                self.send_error(server.status)
                return
            if self.path.startswith("/api/"):
                body = json.dumps({"sha": "abc", "siblings": [
                    {"rfilename": n, "size": len(d),
                     **({"lfs": {"sha256": hashlib.sha256(d).hexdigest()}} if n == "model.bin" else {})}
                    for n, d in FILES.items()
                ]}).encode()
                self.send_response(200)
                self.end_headers()
                self.wfile.write(body)
                return
            body = FILES[self.path.rsplit("/", 1)[1]]
            if server.damage and body is WEIGHTS:
                server.damage -= 1
                body = b"\0" * len(body)
            start = re.match(r"bytes=(\d+)-", self.headers.get("Range") or "")
            body = body[int(start[1]):] if start else body
            self.send_response(206 if start else 200)
            self.end_headers()
            if server.cuts and len(body) > 1_000_000:
                server.cuts -= 1
                self.wfile.write(body[:700_000])
                return
            for i in range(0, len(body), 100_000):
                self.wfile.write(body[i:i + 100_000])
                time.sleep(server.slow)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.asked, server.cuts, server.damage, server.status, server.slow = [], 0, 0, 0, 0
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


@pytest.fixture
def models(hub, tmp_path, monkeypatch):
    monkeypatch.setattr("huggingface_hub.try_to_load_from_cache", lambda *a, **k: None)
    return Models(tmp_path, hub=f"http://127.0.0.1:{hub.server_port}", pause=0.01)


def test_catalog_matches_faster_whisper():
    assert {name: entry[1] for name, entry in CATALOG.items()} == {name: _MODELS[name] for name in CATALOG}


def test_download_installs_only_what_is_needed(models):
    folder = models.ensure("tiny")
    assert {p.name for p in folder.iterdir()} == {"config.json", "tokenizer.json", "model.bin"}
    assert (folder / "model.bin").read_bytes() == WEIGHTS
    assert models.progress("tiny") is None
    models.remove("tiny")
    assert models.path("tiny") is None


def test_dropped_connection_carries_on(models, hub):
    hub.cuts = 1
    assert (models.ensure("tiny") / "model.bin").read_bytes() == WEIGHTS
    assert "bytes=700000-" in [r for _, r in hub.asked]


def test_damaged_file_is_fetched_again(models, hub):
    hub.damage = 1
    assert (models.ensure("tiny") / "model.bin").read_bytes() == WEIGHTS


def test_failures_are_explained_and_can_be_retried(models, hub):
    hub.status = 503
    with pytest.raises(ModelError, match="internet connection"):
        models.ensure("tiny")
    assert models.progress("tiny")["state"] == "error"
    hub.status = 0
    assert models.ensure("tiny")
    assert models.progress("tiny") is None


def test_full_disk_is_noticed_first(models, monkeypatch):
    monkeypatch.setattr(module.shutil, "disk_usage", lambda p: type("U", (), {"free": 10})())
    with pytest.raises(ModelError, match="disk space"):
        models.ensure("tiny")


def test_cancel_cleans_up(models, hub):
    hub.slow = 0.05
    job = models.download("tiny")
    while job["done"] < 300_000:
        time.sleep(0.01)
    models.cancel("tiny")
    assert job["finished"].wait(5)
    assert models.progress("tiny") is None and models.path("tiny") is None
    assert not (models.root / "tiny.part").exists()
