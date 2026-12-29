"""Render a PDF of lecture slides to one image per page."""

import uuid
from pathlib import Path

import pypdfium2 as pdfium

WIDTH = 1600
MAX_PAGES = 400


class SlidesError(Exception):
    """A problem with the PDF that is worth showing to the user."""


def render(pdf_path: Path, folder: Path) -> list[str]:
    """Write the pages into `folder` and return their file names in order."""
    try:
        pdf = pdfium.PdfDocument(str(pdf_path))
    except pdfium.PdfiumError as exc:
        raise SlidesError("This PDF can't be opened. It may be damaged or password protected.") from exc
    folder.mkdir(parents=True, exist_ok=True)
    batch = uuid.uuid4().hex[:8]  # new names each time, so browsers never show an old deck
    names = []
    try:
        if len(pdf) > MAX_PAGES:
            raise SlidesError(f"This PDF has {len(pdf)} pages. The limit is {MAX_PAGES}.")
        for index in range(len(pdf)):
            page = pdf[index]
            width, height = page.get_size()
            scale = WIDTH / max(width, height, 1)
            image = page.render(scale=scale).to_pil().convert("RGB")
            name = f"{batch}-{index:03d}.webp"
            image.save(folder / name, "WEBP", quality=85)
            names.append(name)
            page.close()
    finally:
        pdf.close()
    return names
