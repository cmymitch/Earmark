import io

import numpy as np
from conftest import FakeModels, tone
from fastapi.testclient import TestClient
from PIL import Image

from earmark.app import create_app


def imported(client, new, settle, **fields):
    sid = new(**fields)
    assert client.post(f"/api/sessions/{sid}/import", files={"file": ("a.wav", tone())}).status_code == 204
    return sid, settle(sid)


def test_import_converts_and_transcribes(client, new, settle, whisper):
    sid, s = imported(client, new, settle, terms="OSPF, VyOS")
    assert s["status"] == "ready" and s["t_status"] == "done"
    assert abs(s["duration"] - 3) < 0.1
    assert len(s["segments"]) == 2
    assert whisper.calls[0]["terms"] == "OSPF, VyOS"
    peaks = client.get(f"/api/sessions/{sid}/peaks").json()
    assert 29 <= len(peaks) <= 31 and max(peaks) == 1
    part = client.get(f"/api/sessions/{sid}/audio", headers={"Range": "bytes=0-99"})
    assert part.status_code == 206 and len(part.content) == 100


def test_recording_in_pieces_survives_retries_and_truncation(client, new, settle):
    sid = new()
    base = f"/api/sessions/{sid}"
    data = tone(4)
    assert client.put(f"{base}/chunks/0", content=b"x").status_code == 409  # not started
    assert client.post(f"{base}/record").status_code == 204
    assert client.post(f"{base}/record").status_code == 409  # a second tab can't take over
    assert client.put(f"{base}/chunks/0", content=data[:50000]).status_code == 204
    assert client.put(f"{base}/chunks/0", content=data[:50000]).status_code == 204  # retry
    assert client.put(f"{base}/chunks/2", content=b"x").status_code == 409  # gap
    assert client.put(f"{base}/chunks/1", content=data[50000:100000]).status_code == 204
    assert client.post(f"{base}/finish").status_code == 204
    s = settle(sid)
    assert s["status"] == "ready"
    assert abs(s["duration"] - (100000 - 44) / 32000) < 0.1


def test_unreadable_file_reports_error_and_can_be_retried(client, new, settle):
    sid = new()
    client.post(f"/api/sessions/{sid}/import", files={"file": ("a.mp3", b"not audio at all" * 50)})
    s = settle(sid)
    assert s["status"] == "error" and "format" in s["error"]
    assert client.post(f"/api/sessions/{sid}/import", files={"file": ("a.wav", tone())}).status_code == 204
    assert settle(sid)["status"] == "ready"


def test_transcript_failure_keeps_audio(client, new, settle, whisper):
    whisper.fail = "no model"
    sid, s = imported(client, new, settle)
    assert s["status"] == "ready" and s["t_status"] == "error" and s["t_error"] == "no model"
    whisper.fail = None
    assert client.post(f"/api/sessions/{sid}/transcribe").status_code == 204
    assert settle(sid)["t_status"] == "done"


def test_unfinished_work_resumes_after_restart(tmp_path, whisper):
    first = create_app(tmp_path, whisper, FakeModels(tmp_path))  # never started, so its queue never runs
    c = TestClient(first, base_url="http://127.0.0.1")
    sid = c.post("/api/sessions", json={"title": "x"}).json()["id"]
    c.post(f"/api/sessions/{sid}/import", files={"file": ("a.wav", tone())})
    assert c.get(f"/api/sessions/{sid}").json()["status"] == "processing"
    with TestClient(create_app(tmp_path, whisper, FakeModels(tmp_path)), base_url="http://127.0.0.1") as c2:
        for _ in range(200):
            s = c2.get(f"/api/sessions/{sid}").json()
            if s["t_status"] == "done":
                break
            __import__("time").sleep(0.05)
    assert s["t_status"] == "done"


def test_notes_tasks_search_and_export(client, new, settle):
    sid, s = imported(client, new, settle, title="Routing: week 1", course="CMP314")
    add = lambda **n: client.post(f"/api/sessions/{sid}/notes", json=n).json()
    add(text="Area 0", label="heading", t=0.5)
    task = add(text="Read *RFC* 2328", label="task", t=2)
    add(text="100% sure", t=1)
    assert client.post(f"/api/sessions/{sid}/notes", json={"text": "x", "label": "evil"}).status_code == 422
    assert [t["id"] for t in client.get("/api/tasks").json()] == [task["id"]]

    kinds = lambda q: [h["kind"] for h in client.get("/api/search", params={"q": q}).json()]
    assert kinds("100%") == ["note", "transcript"]  # % is literal
    assert kinds("cmp314") == ["session"]
    assert kinds("state link") == ["transcript"]
    assert kinds("zzz") == []

    client.patch(f"/api/notes/{task['id']}", json={"done": True})
    assert client.get("/api/tasks").json() == []
    client.patch(f"/api/segments/{s['segments'][0]['id']}", json={"text": "Corrected."})
    reply = client.get(f"/api/sessions/{sid}/export")
    assert "Routing%20week%201.md" in reply.headers["content-disposition"]
    text = reply.text
    assert "### [0:00] Area 0" in text and "- [x] [0:02] Read \\*RFC\\* 2328" in text
    assert "Corrected." in text and "\\<b\\>" in text


def test_slides(client, new):
    sid = new()
    pages = [Image.new("RGB", (400, 300), c) for c in ("red", "blue")]
    pdf = io.BytesIO()
    pages[0].save(pdf, "PDF", save_all=True, append_images=pages[1:])
    assert client.post(f"/api/sessions/{sid}/slides", files={"file": ("s.pdf", pdf.getvalue())}).status_code == 204
    client.post(f"/api/sessions/{sid}/marks", json={"t": 4, "idx": 1})
    s = client.get(f"/api/sessions/{sid}").json()
    assert len(s["slides"]) == 2 and s["marks"] == [{"t": 4, "idx": 1}]
    assert client.get(f"/api/sessions/{sid}/slides/1").headers["content-type"] == "image/webp"
    bad = client.post(f"/api/sessions/{sid}/slides", files={"file": ("s.pdf", b"nope")})
    assert bad.status_code == 422
    assert len(client.get(f"/api/sessions/{sid}").json()["slides"]) == 2  # old deck kept


def test_delete_removes_files(client, new, settle, tmp_path):
    sid, _ = imported(client, new, settle)
    assert client.delete(f"/api/sessions/{sid}").status_code == 204
    assert client.get(f"/api/sessions/{sid}").status_code == 404
    assert not (tmp_path / "sessions" / str(sid)).exists()


def test_other_sites_are_refused(client):
    body = {"title": "x"}
    assert client.post("/api/sessions", json=body, headers={"Origin": "https://evil.example"}).status_code == 403
    assert client.post("/api/sessions", json=body, headers={"Origin": "null"}).status_code == 403
    assert client.get("/api/sessions", headers={"Host": "evil.example"}).status_code == 400
    assert client.post("/api/sessions", json=body, headers={"Origin": "http://127.0.0.1:8756"}).status_code == 201


def test_settings(client):
    good = {"device": "cpu", "language": "en"}
    assert client.put("/api/settings", json=good).status_code == 204
    assert client.get("/api/settings").json().items() >= good.items()
    assert client.put("/api/settings", json={**good, "device": "toaster"}).status_code == 422
    assert client.post("/api/models/evil/use").status_code == 404
    assert client.post("/api/models/base/use").status_code == 204
    assert client.get("/api/models").json()["chosen"] == "base"


def test_shrink_keeps_the_loudest_moment():
    from earmark.audio import MAX_PEAKS, shrink
    values = np.full(10_000, 0.1)
    values[5000] = 0.5
    small = shrink(values.tolist())
    assert len(small) == MAX_PEAKS and max(small) == 1
