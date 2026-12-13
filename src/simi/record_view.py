"""Read-only presentation of an approved record. Never infer tasks from the transcript."""

import json
from dataclasses import dataclass
from html import escape

from simi.branding import ASSETS, brand_css, logo


@dataclass(frozen=True)
class Entry:
    text: str
    citations: tuple[int, ...]
    owner: str = ""
    prior_meeting: int | None = None

    @property
    def source(self):
        prefix = f"Meeting {self.prior_meeting} · " if self.prior_meeting else ""
        return prefix + " · ".join(f"Message {n}" for n in self.citations)


@dataclass(frozen=True)
class Section:
    title: str
    entries: tuple[Entry, ...]
    fallback: str = ""


@dataclass(frozen=True)
class RecordView:
    title: str
    participants: str
    position: str
    note: str
    actions: tuple[Section, ...]
    explanation: Section
    shared: Section
    questions: Section | None

    def download(self):
        lines = [self.title, self.participants, "", "Position at close", self.position]
        if self.note:
            lines.extend(["", self.note])
        for section in (*self.actions, self.questions, self.explanation, self.shared):
            if section is None:
                continue
            lines.extend(["", section.title, "-" * len(section.title)])
            if not section.entries:
                lines.append(section.fallback)
            previous = ""
            for item in section.entries:
                if item.owner and item.owner != previous:
                    if previous:
                        lines.append("")
                    lines.append(item.owner)
                previous = item.owner
                lines.append(f"- {item.text} [{item.source}]")
        return "\n".join(lines) + "\n"


def record_view(meeting, messages, name, participant, previous_messages):
    record = json.loads(meeting["record_json"])
    sources = {
        prior: {msg["id"]: n for n, msg in enumerate(rows, 1)}
        for prior, rows in ((False, messages), (True, previous_messages))
    }

    def entry(row, *, action=False):
        prior = row.get("meeting_number")
        numbers = sources[prior is not None]
        citations = tuple(sorted({numbers[ref] for ref in row["evidence_ids"]}))
        text = row["text"]
        # Only split the service's exact owner prefix. Older free text stays intact.
        if action:
            for owner in sorted((name, participant), key=len, reverse=True):
                prefix = f"{owner} — "
                if text.startswith(prefix) and text[len(prefix) :].strip():
                    return Entry(text[len(prefix) :], citations, owner, prior)
        return Entry(text, citations, prior_meeting=prior)

    actions = []
    for key, title in (("commitments", "Agreed follow-ups"), ("carried_forward", "Carried forward")):
        groups = {"": []}
        for row in record.get(key, []):
            item = entry(row, action=True)
            groups.setdefault(item.owner, []).append(item)
        if any(groups.values()):
            # Unlabelled legacy items always precede owner headings. Keep each promise and citation.
            actions.append(Section(title, tuple(item for group in groups.values() for item in group)))

    unanswered = json.loads(meeting["checkpoint_json"])["unanswered_turn_id"]
    questions = tuple(entry(row) for row in record["unresolved"])
    return RecordView(
        f"Meeting {meeting['number']} record",
        f"{name} with {participant}",
        record["stance"].strip(),
        "This meeting ended with one participant message unanswered." if unanswered else "",
        tuple(actions),
        Section(
            "Why this position",
            tuple(entry(row) for row in record["reasons"]),
            "No public reason was recorded for this meeting.",
        ),
        Section(
            "What was shared",
            tuple(entry(row) for row in record["shared"]),
            "No shared information was recorded for this meeting.",
        ),
        Section("Open questions", questions) if questions else None,
    )


def _section_html(section):
    parts = [f"<section><h2>{escape(section.title)}</h2>"]
    if not section.entries:
        parts.append(f"<p>{escape(section.fallback)}</p>")
    previous = ""
    for item in section.entries:
        parts.append('<div class="entry">')
        if item.owner and item.owner != previous:
            parts.append(f'<h3 class="record-owner"><bdi>{escape(item.owner)}</bdi></h3>')
        previous = item.owner
        parts.append(f"<p>{escape(item.text)}</p><small>{escape(item.source)}</small></div>")
    return "".join(parts) + "</section>"


def record_html(view: RecordView) -> str:
    """Portable, script-free download of the same approved fields as plain text."""
    sections = [*view.actions]
    if view.questions:
        sections.append(view.questions)
    aside = ""
    if sections:
        actions = "".join(_section_html(section) for section in sections)
        aside = f'<aside class="record-actions">{actions}</aside>'
    note = f'<p class="note">{escape(view.note)}</p>' if view.note else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy"
 content="default-src 'none'; style-src 'unsafe-inline'; font-src data:; img-src data:; base-uri 'none'">
<title>{escape(view.title)} · {escape(view.participants)}</title>
<style>{brand_css()}{(ASSETS / "print.css").read_text()}</style>
</head><body><main>
<header>{logo()}<span>{escape(view.title)}</span></header>
<h1><bdi>{escape(view.participants)}</bdi></h1>
<section class="record-position"><h2>Position at close</h2><p>{escape(view.position)}</p></section>
{note}<div class="{"columns" if aside else ""}">
<div class="details">{_section_html(view.explanation)}{_section_html(view.shared)}</div>
{aside}</div></main></body></html>"""
