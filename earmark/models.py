"""Find, download and remove Whisper models.

Downloads go straight to files in the data folder, so progress is exact, a
dropped connection carries on where it stopped, and nothing half-finished is
ever mistaken for a model.
"""

import hashlib
import json
import logging
import os
import shutil
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from . import whisper

log = logging.getLogger(__name__)

MB = 1_000_000
CATALOG = {
    "tiny": ("Tiny", "Systran/faster-whisper-tiny", 78 * MB, "Fastest, but makes the most mistakes"),
    "base": ("Base", "Systran/faster-whisper-base", 148 * MB, "Fast, fine for clear speech"),
    "small": ("Small", "Systran/faster-whisper-small", 486 * MB, "Good balance for most laptops"),
    "medium": ("Medium", "Systran/faster-whisper-medium", 1530 * MB, "More accurate, slow without a graphics card"),
    "large-v3-turbo": ("Large Turbo", "mobiuslabsgmbh/faster-whisper-large-v3-turbo", 1620 * MB,
                       "Very accurate, quick with an Nvidia graphics card"),
    "large-v3": ("Large", "Systran/faster-whisper-large-v3", 3090 * MB, "Most accurate and slowest"),
}
WANTED = {"config.json", "preprocessor_config.json", "tokenizer.json", "vocabulary.json", "vocabulary.txt", "model.bin"}
HUB = "https://huggingface.co"
ATTEMPTS = 6


class ModelError(Exception):
    """A problem worth showing to the user."""


class Models:
    def __init__(self, root: Path, hub: str = HUB, pause: float = 2):
        self.root = Path(root) / "models"
        self.hub = hub
        self.pause = pause
        self._lock = threading.Lock()
        self._jobs: dict[str, dict] = {}

    # Looking

    def recommended(self) -> str:
        if whisper.gpu_ready():
            return "large-v3-turbo"
        return "small" if (os.cpu_count() or 1) >= 8 else "base"

    def path(self, name: str) -> Path | None:
        """Where an installed model is, including ones other apps already downloaded."""
        own = self.root / name
        if (own / "model.bin").exists():
            return own
        try:
            from huggingface_hub import try_to_load_from_cache

            found = [try_to_load_from_cache(CATALOG[name][1], f) for f in ("model.bin", "config.json", "tokenizer.json")]
        except Exception:
            return None
        return Path(found[0]).parent if all(isinstance(f, str) for f in found) else None

    def progress(self, name: str) -> dict | None:
        job = self._jobs.get(name)
        return {key: job[key] for key in ("state", "done", "total", "error")} if job else None

    def list(self) -> list[dict]:
        return [
            {
                "name": name, "title": title, "about": about, "size": size,
                "installed": self.path(name) is not None,
                "removable": (self.root / name).exists(),
                "download": self.progress(name),
            }
            for name, (title, _repo, size, about) in CATALOG.items()
        ]

    # Changing

    def download(self, name: str) -> dict:
        """Start a download, or join the one already running."""
        with self._lock:
            job = self._jobs.get(name)
            if job and job["state"] == "downloading":
                return job
            job = {
                "state": "downloading", "done": 0, "total": CATALOG[name][2], "error": "",
                "cancel": threading.Event(), "finished": threading.Event(),
            }
            self._jobs[name] = job
        threading.Thread(target=self._work, args=(name, job), daemon=True).start()
        return job

    def ensure(self, name: str) -> Path:
        """Return the model's folder, downloading it first if needed."""
        found = self.path(name)
        if found:
            return found
        job = self.download(name)
        job["finished"].wait()
        found = self.path(name)
        if not found:
            raise ModelError(job["error"] or "The model download was cancelled.")
        return found

    def cancel(self, name: str) -> None:
        job = self._jobs.get(name)
        if job:
            job["cancel"].set()

    def remove(self, name: str) -> None:
        shutil.rmtree(self.root / name, ignore_errors=True)

    # Downloading

    def _work(self, name: str, job: dict) -> None:
        try:
            self._fetch(name, job)
            job["state"] = "done"
        except ModelError as exc:
            job["error"] = str(exc)
            job["state"] = "error"
        except Exception as exc:
            log.exception("Downloading %s failed", name)
            job["error"] = f"The download failed: {exc}"
            job["state"] = "error"
        if job["cancel"].is_set() and job["state"] != "done":
            shutil.rmtree(self.root / f"{name}.part", ignore_errors=True)
        with self._lock:
            # A finished or cancelled download needs no more mention; an error stays visible.
            if job["state"] == "done" or job["cancel"].is_set():
                job["error"] = ""
                self._jobs.pop(name, None)
        job["finished"].set()

    def _open(self, url: str, start: int = 0):
        headers = {"User-Agent": "earmark"}
        if start:
            headers["Range"] = f"bytes={start}-"
        return urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=30)

    def _retry(self, job: dict, step):
        for attempt in range(1, ATTEMPTS + 1):
            try:
                return step()
            except urllib.error.HTTPError as exc:
                if exc.code < 500 and exc.code not in (408, 429):
                    raise ModelError(f"The model site refused the download (error {exc.code}).") from exc
                problem = exc
            except (OSError, ValueError) as exc:  # URLError and timeouts are OSErrors
                if getattr(exc, "errno", None) == 28:
                    raise ModelError("There isn't enough free disk space for this model.") from exc
                problem = exc
            log.warning("Model download attempt %s failed: %s", attempt, problem)
            if job["cancel"].wait(self.pause * attempt):
                raise ModelError("Cancelled.")
        raise ModelError("Couldn't reach the model site. Check your internet connection, then try again. "
                         "The download will carry on from where it stopped.") from problem

    def _fetch(self, name: str, job: dict) -> None:
        repo = CATALOG[name][1]

        def listing():
            with self._open(f"{self.hub}/api/models/{repo}?blobs=true") as reply:
                return json.load(reply)

        info = self._retry(job, listing)
        files = [f for f in info["siblings"] if f["rfilename"] in WANTED]
        if "model.bin" not in {f["rfilename"] for f in files}:
            raise ModelError("The model site has changed and this model can't be found.")
        job["total"] = sum(f["size"] for f in files)

        folder = self.root / f"{name}.part"
        folder.mkdir(parents=True, exist_ok=True)
        have = sum(p.stat().st_size for p in folder.iterdir())
        if shutil.disk_usage(folder).free < job["total"] - have + 200 * MB:
            raise ModelError(f"There isn't enough free disk space. This model needs {job['total'] / 1e9:.1f} GB.")

        before = 0
        for file in files:
            digest = (file.get("lfs") or {}).get("sha256", "")
            url = f"{self.hub}/{repo}/resolve/{info['sha']}/{file['rfilename']}"
            self._file(job, url, folder / file["rfilename"], file["size"], digest, before)
            before += file["size"]
        shutil.rmtree(self.root / name, ignore_errors=True)
        for attempt in range(10):
            try:
                os.replace(folder, self.root / name)
                return
            except PermissionError:  # Windows: a virus scanner is still reading the new files
                if attempt == 9:
                    raise
                time.sleep(1)

    def _file(self, job: dict, url: str, target: Path, size: int, digest: str, before: int) -> None:
        # The digest is in the name, so a newer version never continues an older file.
        partial = target.with_name(f"{target.name}.{digest[:12] or size}.tmp")

        def step():
            start = partial.stat().st_size if partial.exists() else 0
            if start > size:
                partial.unlink()
                start = 0
            job["done"] = before + start
            if start < size:
                with self._open(url, start) as reply:
                    resumed = start and reply.status == 206
                    if start and not resumed:
                        job["done"] = before
                    with open(partial, "ab" if resumed else "wb") as out:
                        while block := reply.read(256 * 1024):
                            if job["cancel"].is_set():
                                raise ModelError("Cancelled.")
                            out.write(block)
                            job["done"] += len(block)
            if partial.stat().st_size != size:
                raise OSError("the connection closed early")
            if digest:
                with open(partial, "rb") as check:
                    if hashlib.file_digest(check, "sha256").hexdigest() != digest:
                        partial.unlink()
                        raise OSError("the file arrived damaged")

        if not target.exists():
            self._retry(job, step)
            os.replace(partial, target)
        job["done"] = before + size
