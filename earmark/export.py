"""Write a session out as Markdown."""

import re


def stamp(seconds: float) -> str:
    total = int(seconds)
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def plain(text: str) -> str:
    """Escape what Markdown would otherwise treat as formatting."""
    return re.sub(r"([\\`*_\[\]<>#])", r"\\\1", text)


def markdown(session, notes, segments, marks) -> str:
    lines = [f"# {plain(session['title'])}", ""]
    if session["course"]:
        lines += [f"Course: {plain(session['course'])}  "]
    lines += [f"Date: {session['created_at'][:10]}", "", "## Notes", ""]

    items = [(note["t"] if note["t"] is not None else -1, 1, note) for note in notes]
    items += [(mark["t"], 0, mark) for mark in marks]
    for when, kind, item in sorted(items, key=lambda entry: entry[:2]):
        time = f"[{stamp(when)}] " if when >= 0 else ""
        if kind == 0:
            lines += ["", f"*{time}Slide {item['idx'] + 1}*", ""]
            continue
        text = plain(item["text"]).replace("\n", "\n  ")
        label = item["label"]
        if label == "heading":
            lines += ["", f"### {time}{text.replace(chr(10), ' ') or 'Heading'}", ""]
        elif label == "task":
            lines += [f"- [{'x' if item['done'] else ' '}] {time}{text or 'Task'}"]
        elif label == "note":
            lines += [f"- {time}{text}"]
        else:
            lines += [f"- {time}**{label.capitalize()}** {text}".rstrip()]
    if not items:
        lines += ["No notes."]

    if segments:
        lines += ["", "## Transcript", ""]
        for segment in segments:
            lines += [f"[{stamp(segment['start'])}] {plain(segment['text'])}", ""]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip() + "\n"
