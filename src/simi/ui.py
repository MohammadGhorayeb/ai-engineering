"""Participant-facing views. SQLite remains the source of truth on every rerun."""

import logging
import re
import time
from html import escape
from pathlib import Path

import streamlit as st

from simi import branding
from simi.budget import BudgetExceeded
from simi.llm import ModelUnavailable
from simi.loader import read_sheet
from simi.record_view import record_html, record_view
from simi.service import TEXT_ONLY, ConversationMismatch, TurnFailed, make_service
from simi.storage import BusyConversation, identifier

ASSETS = Path(__file__).parent
LOG = logging.getLogger(__name__)


def perform(action, progress):
    try:
        with st.spinner(progress):
            action()
    except (TurnFailed, ModelUnavailable, BudgetExceeded, BusyConversation, ConversationMismatch) as error:
        st.session_state["notice"] = str(error)
    except Exception as error:
        LOG.warning("Application action failed (%s)", type(error).__name__)
        st.session_state["notice"] = "This action could not be completed. Check the configuration and retry."
    st.rerun()


def masthead(participant):
    identity = ""
    if participant:
        identity = f'<div class="identity"><i>{escape(participant[:1].upper())}</i><bdi>{escape(participant)}</bdi></div>'
    st.html(f"""
        <div class="masthead">
          {branding.logo()}
          {identity}
        </div>""")


def welcome(service, name):
    with st.container(key="welcome"):
        intro, art = st.columns([1, 1], vertical_alignment="center", gap="small")
        with intro:
            st.html(f"""
                <div class="eyebrow">Meeting 1 of 2</div>
                <h1 class="welcome-title">Meet with<br><bdi>{escape(name)}</bdi></h1>
                <p class="lead">Start a text conversation. When you end the meeting,
                you’ll get a record of what was shared and where things stand.</p>""")
            if st.button(
                "Start meeting 1", type="primary", icon=":material/arrow_forward:", icon_position="right"
            ):
                perform(service.start, "Preparing your meeting…")
        with art:
            st.image((ASSETS / "meeting.svg").read_text(), width="stretch")
    st.html("""
        <div class="guide">
          <div><b>Two meetings</b><p>Allow about 15 minutes for each. There’s no timer.</p></div>
          <div><b>Saved automatically</b><p>Reopen the app on this device to pick up where you left off.</p></div>
          <div><b>Meeting records</b><p>Review each decision alongside the messages that support it.</p></div>
        </div>""")


def transcript_line(number, message):
    speaker = "Character" if message["role"] == "assistant" else "Participant"
    st.caption(f"Message {number} · {speaker}")
    st.text(message["content"])
    if message["turn_status"] == "abandoned":
        st.caption("Saved · Not processed")


def record_section(section, messages, previous_messages, *, action=False):
    st.markdown(f"**{section.title}**")
    if not section.entries:
        st.caption(section.fallback)
    previous = ""
    for item in section.entries:
        if item.owner and item.owner != previous:
            st.html(f'<div class="record-owner"><bdi>{escape(item.owner)}</bdi></div>')
        previous = item.owner
        with st.container(gap="xxsmall"):
            st.text(item.text)
            label = f"Exact wording · {item.source}" if action and not item.prior_meeting else item.source
            with st.popover(label, icon=":material/format_quote:"):
                rows = previous_messages if item.prior_meeting else messages
                for i in item.citations:
                    transcript_line(i, rows[i - 1])


def show_record(meeting, messages, name, participant, previous_messages, *, expanded):
    number = meeting["number"]
    view = record_view(meeting, messages, name, participant, previous_messages)
    with st.expander(view.title, expanded=expanded, icon=":material/description:"):
        with st.container(horizontal=True, vertical_alignment="center", key=f"recordbar-{number}"):
            st.html(
                f'<div class="record-meta"><bdi>{escape(view.participants)}</bdi>'
                f" · {len(messages)} {'message' if len(messages) == 1 else 'messages'}</div>"
            )
            st.download_button(
                "Download record",
                record_html(view),
                f"meeting-{number}-record.html",
                mime="text/html",
                type="primary",
                icon=":material/download:",
                on_click="ignore",
            )
            st.download_button(
                "Plain text",
                view.download(),
                f"meeting-{number}-record.txt",
                mime="text/plain",
                icon=":material/description:",
                on_click="ignore",
            )
        with st.container(key=f"position-{number}"):
            st.markdown("**Position at close**")
            st.text(view.position)
        if view.note:
            with st.container(key=f"unanswered-{number}"):
                st.caption(view.note)
        with st.container(key=f"summary-{number}"):
            if view.actions or view.questions:
                details, next_steps = st.columns([1.25, 1], gap="large")
                with next_steps:
                    with st.container(key=f"actions-{number}"):
                        for section in view.actions:
                            record_section(section, messages, previous_messages, action=True)
                        if view.questions:
                            record_section(view.questions, messages, previous_messages)
            else:
                details = st.container()
            with details:
                record_section(view.explanation, messages, previous_messages)
                record_section(view.shared, messages, previous_messages)
        if messages and st.toggle("Show meeting transcript", key="transcript-" + meeting["id"]):
            for i, message in enumerate(messages, 1):
                transcript_line(i, message)


def records(service, ended, name, participant, active):
    for meeting in reversed(ended):
        number = meeting["number"]
        if meeting["record_status"] == "ready":
            messages = service.store.messages(
                service.config.conversation_id, meeting["id"], meeting["boundary"]
            )
            previous = []
            if number > 1:
                prior = ended[number - 2]
                previous = service.store.messages(
                    service.config.conversation_id, prior["id"], prior["boundary"]
                )
            show_record(
                meeting, messages, name, participant, previous, expanded=not active and meeting == ended[-1]
            )
        else:
            st.info(f"Meeting {number} is saved. Its record is {meeting['record_status']}.")
            if st.button(f"Retry meeting {number} record", key="record-" + meeting["id"]):
                perform(lambda: service.generate_record(meeting["id"]), "Preparing the meeting record…")


def send_message(service, meeting_id, turn_id, text):
    # Only animate replies after review and the atomic save have succeeded.
    service.send(meeting_id, turn_id, text)
    st.session_state["stream_turn"] = turn_id


def stream_reply(content):
    # Keep the same plain-text renderer as history. Slice the original so
    # punctuation, line breaks and spacing survive the reveal.
    ends = [word.end() for word in re.finditer(r"\S+", content)]
    output = st.empty()
    delay = min(0.065, 4.0 / max(1, len(ends)))
    for end in ends[:-1]:
        output.text(content[:end])
        time.sleep(delay)
    output.text(content)


def bubble(role, name, content, status="completed", *, stream=False):
    # Render dialogue as plain text, including untrusted Markdown, URLs and HTML.
    with st.chat_message(role):
        st.html(f'<div class="byline {role}"><bdi>{escape(name)}</bdi></div>')
        if stream and role == "assistant" and status == "completed":
            stream_reply(content)
        elif len(content) > 2000:
            with st.expander(f"Long message · {len(content):,} characters"):
                st.text(content)
        else:
            st.text(content)
        if status == "abandoned":
            st.caption("Saved · Not processed")
        elif role == "user" and status != "completed":
            st.caption("Saved · Awaiting a completed response")


def live_meeting(service, active, name, notice):
    mid = active["id"]
    stream_turn = st.session_state.pop("stream_turn", None)
    messages = service.store.messages(service.config.conversation_id, mid)
    pending = service.store.pending_turn(mid)
    with st.container(key="room"):
        with st.container(horizontal=True, vertical_alignment="center", key="roomhead"):
            st.html(f"""
                <div class="person"><i>{escape(name[:1].upper())}</i>
                  <div><h1><bdi>{escape(name)}</bdi></h1>
                  <span>Meeting {active["number"]} of 2 · In progress</span></div>
                </div>""")
            label = "End meeting with message unanswered" if pending else "End meeting"
            if st.button(label, icon=":material/stop_circle:"):
                perform(lambda: service.end(mid, allow_unanswered=bool(pending)), "Preparing your record…")
        if pending:
            with st.container(key="recovery", horizontal=True, vertical_alignment="center"):
                if notice:
                    st.warning(notice)
                else:
                    st.info("Your last message is saved. Retry to complete the response.")
                if st.button("Retry response", type="primary"):
                    perform(
                        lambda: send_message(service, mid, pending["id"], pending["content"]),
                        "Retrying your message…",
                    )
        elif notice:
            st.warning(notice)
        thread = st.container(height=430, border=False, key="thread")
        with thread:
            if not messages:
                intro = st.empty()
                intro.html(f"""
                    <div class="empty"><img class="empty-mark" alt="" src="data:image/png;base64,{branding.mark()}">
                    <h2>Start the conversation</h2>
                    <p>Send a message to <bdi>{escape(name)}</bdi> below.</p></div>""")
            for message in messages:
                role = message["role"]
                bubble(
                    role,
                    "You" if role == "user" else name,
                    message["content"],
                    message["turn_status"],
                    stream=message["turn_id"] == stream_turn,
                )
        submitted = st.chat_input("Your message · Text only", disabled=bool(pending), accept_file="multiple")
        if submitted is None or pending:
            return
        text = getattr(submitted, "text", submitted)
        if (
            getattr(submitted, "files", None)
            or getattr(submitted, "audio", None)
            or not isinstance(text, str)
            or "\x00" in text
        ):
            st.warning(TEXT_ONLY)
            return
        if text.strip():
            if not messages:
                intro.empty()
            with thread:
                bubble("user", "You", text)
            request_id = identifier()
            perform(lambda: send_message(service, mid, request_id, text), "Waiting for a reply…")


def main():
    st.set_page_config(
        page_title="Simi · Meetings", page_icon=str(branding.ICON), layout="wide"
    )
    st.html(f"<style>{branding.brand_css()}</style>")
    st.html(ASSETS / "ui.css")
    try:
        service = make_service()
        conversation = service.conversation()
        meetings = service.meetings()
        if conversation:
            name = service.character().source.name
            participant = conversation["participant_name"]
        else:
            # Preview only the public name. No import or paid call until Start.
            name = read_sheet(service.config.sheet)[2].name
            participant = service.config.participant_name
    except ConversationMismatch as error:
        masthead(None)
        st.error(str(error))
        return
    except Exception as error:
        LOG.warning("Configuration failed (%s)", type(error).__name__)
        masthead(None)
        st.error("Couldn’t open the meeting. Check the character sheet and local settings in README.md.")
        return
    masthead(participant)
    notice = st.session_state.pop("notice", None)
    active = meetings[-1] if meetings and meetings[-1]["status"] == "active" else None
    if active:
        live_meeting(service, active, name, notice)
    else:
        if notice:
            st.warning(notice)
        if not meetings:
            welcome(service, name)
            return
        st.html(
            f'<div class="eyebrow">Meeting records</div><h1 class="record-title"><bdi>{escape(name)}</bdi></h1>'
        )
        if len(meetings) == 1:
            if st.button(
                "Start meeting 2", type="primary", icon=":material/arrow_forward:", icon_position="right"
            ):
                perform(lambda: service.start(meetings[0]["id"]), "Resuming your conversation…")
        else:
            st.success("Both meetings are complete. Your conversation is saved.")
    records(service, [m for m in meetings if m["status"] == "ended"], name, participant, active)
