"""Fit long text without creating separate conversational turns or invented evidence."""

import hashlib
import json

from simi.schemas import StrictModel

# Limits are in JSON-encoded UTF-8 bytes, including escaped characters.
# Leave space for the worksheet, review draft, rules and response schema.
PAGE_BYTES = 48_000
HISTORY_BYTES = 88_000
EXCERPT_BYTES = 14_000


class FocusNeeded(ValueError):
    pass


class Selection(StrictModel):
    keep: list[int]
    needs_focus: bool


def size(value):
    return len(json.dumps(value, ensure_ascii=False).encode("utf-8"))


def passages(text):
    """Lossless, contiguous offsets. Prefer line breaks and then word boundaries."""
    start = 0
    while start < len(text):
        stop = min(start + 720, len(text))
        if stop < len(text):
            for mark in ("\n", " "):
                cut = text.rfind(mark, start + 360, stop)
                if cut >= 0:
                    stop = cut + 1
                    break
        yield start, stop
        start = stop


def pages(text, spans):
    page = []
    used = 2
    for i, (start, stop) in enumerate(spans):
        item = {"id": i, "text": text[start:stop]}
        cost = size(item) + 2
        if page and used + cost > PAGE_BYTES:
            yield page
            page, used = [], 2
        page.append(item)
        used += cost
    if page:
        yield page


def render(text, spans, keep):
    parts = []
    previous = -1
    for i in sorted(keep):
        start, stop = spans[i]
        if start != previous and parts:
            parts.append("\n[…]\n")
        parts.append(text[start:stop])
        previous = stop
    return "".join(parts)


def select(runner, store, entry):
    text = entry["content"]
    spans = list(passages(text))
    indices = set()
    for page in pages(text, spans):
        digest = hashlib.sha256(json.dumps(page, ensure_ascii=False).encode()).hexdigest()
        saved = store.selected_passages(entry["id"], digest)
        if saved is None:
            selection = runner.run("select", Selection, {"passages": page})
            if selection.needs_focus:
                raise FocusNeeded
            saved = selection.keep
            if not set(saved) <= {item["id"] for item in page}:
                raise ValueError("Invalid passage selection.")
            store.save_passages(entry["id"], digest, saved)
        indices.update(saved)
    if not indices:
        raise FocusNeeded
    # Preserve original order and don't join words across omitted material.
    excerpt = render(text, spans, indices)
    if size(excerpt) > EXCERPT_BYTES:
        raise FocusNeeded
    return {**entry, "content": excerpt, "excerpted": True}


def prepare(messages, store, runner, budget=HISTORY_BYTES):
    """Make one immutable model view. SQLite retains the full original text."""
    result = [dict(m) for m in messages]
    total = size(result)
    for entry in sorted(result, key=lambda m: size(m["content"]), reverse=True):
        if entry["role"] != "user":
            continue
        if entry["turn_status"] == "abandoned":
            entry["content"] = "[Unanswered input omitted]"
            total = size(result)
            continue
        if size(entry["content"]) <= PAGE_BYTES and (total <= budget or size(entry["content"]) < 4000):
            continue
        entry.update(select(runner, store, entry))
        total = size(result)
    if total > budget:
        raise FocusNeeded
    return result
