import pytest
from streamlit.testing.v1 import AppTest

from simi.config import ROOT
from simi.llm import CONTEXT_BOUND, input_bound
from simi.long_text import PAGE_BYTES, pages, passages, size
from simi.service import TEXT_ONLY, TurnFailed
from tests.support import ScriptedRunner, service_at
from tests.integration.test_ui import button


class Reader(ScriptedRunner):
    def __init__(self):
        super().__init__()
        self.seen = []
        self.dense = False
        self.invalid = False

    def run(self, stage, schema, payload):
        assert input_bound(stage, schema, payload) < CONTEXT_BOUND
        if stage == "select":
            self.seen.append(payload["passages"])
            keep = [p["id"] for p in payload["passages"] if "IMPORTANT" in p["text"]]
            return schema(keep=[-10] if self.invalid else keep, needs_focus=self.dense)
        if stage == "interpret":
            msg = payload["messages"][-1]
            if msg.get("excerpted"):
                assert "IMPORTANT initial" in msg["content"]
                assert "IMPORTANT correction" in msg["content"]
                assert msg["content"].endswith("IMPORTANT last")
                # A test interpreter produces short public notes like the live interpreter.
                payload = {
                    **payload,
                    "messages": [*payload["messages"][:-1], {**msg, "content": "A corrected report."}],
                }
        return super().run(stage, schema, payload)


def huge():
    return (
        "IMPORTANT initial\n"
        + "ی中📦 schedule " * 10000
        + "\nIMPORTANT correction\n"
        + "filler " * 14000
        + "\nIMPORTANT last"
    )


def test_split_lossless_and_in_bounds():
    text = huge() + "\\\n\t" * 2000
    sections = list(pages(text, list(passages(text))))
    assert len(sections) > 2 and all(size(x) <= PAGE_BYTES for x in sections)
    assert "".join(p["text"] for group in sections for p in group) == text


def test_long_message_survives_retry_restart_and_record(tmp_path):
    r = Reader()
    s = service_at(tmp_path, r)
    m = s.start()
    text = huge()
    r.fail_stage = "speak"
    with pytest.raises(TurnFailed):
        s.send(m["id"], "huge", text)
    assert len(r.seen) > 2
    assert "".join(p["text"] for group in r.seen for p in group) == text
    assert s.conversation()["revision"] == 0
    r = Reader()
    s = service_at(tmp_path, r)
    reply = s.send(m["id"], "huge", text)
    assert s.send(m["id"], "huge", text) == reply
    assert s.conversation()["revision"] == 1
    assert [m["content"] for m in s.store.messages(s.config.conversation_id)] == [text, reply]
    first = s.end(m["id"])
    assert first["record_status"] == "ready"
    record = next(p for stage, p in r.calls if stage == "record")
    assert record["messages"][0]["excerpted"]
    second = s.start(m["id"])
    s.send(second["id"], "again", "Hello")
    assert not r.seen
    assert s.conversation()["revision"] == 2


@pytest.mark.parametrize("bad", [None, 123, {}, b"abc", "a\x00b"])
def test_nontext_rejected_before_persistence(tmp_path, bad):
    s = service_at(tmp_path)
    with pytest.raises(ValueError, match="only accept text"):
        s.send("none", "invalid", bad)
    assert s.conversation() is None and not s.runner.calls


@pytest.mark.parametrize("mixed", [False, True])
def test_attachment_ui_rejected_without_model_or_storage(monkeypatch, tmp_path, mixed):
    import simi.ui

    s = service_at(tmp_path)
    monkeypatch.setattr(simi.ui, "make_service", lambda: s)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
    button(app, "Start meeting 1").click().run()
    count = len(s.runner.calls)
    widget = app.chat_input[0].upload("ignored.png", b"image", "image/png")
    if mixed:
        widget.set_value("Do not process this partial message.")
    widget.run()
    assert not app.exception and [x.value for x in app.warning] == [TEXT_ONLY]
    assert len(s.runner.calls) == count and not s.store.messages(s.config.conversation_id)
    app.chat_input[0].set_value("Hello").run()
    assert len(app.chat_message) == 2


def test_no_truncation_of_text_over_old_ui_limit(monkeypatch, tmp_path):
    import simi.ui

    s = service_at(tmp_path)
    monkeypatch.setattr(simi.ui, "make_service", lambda: s)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=20).run()
    button(app, "Start meeting 1").click().run()
    content = "text " * 1500 + "last"
    app.chat_input[0].set_value(content).run()
    assert not app.exception and len(app.chat_message) == 2
    assert s.store.messages(s.config.conversation_id)[0]["content"] == content


def test_dense_input_leaves_room_for_new_message(tmp_path):
    r = Reader()
    r.dense = True
    s = service_at(tmp_path, r)
    m = s.start()
    with pytest.raises(TurnFailed, match="shorter"):
        s.send(m["id"], "dense", huge())
    assert not s.store.pending_turn(m["id"])
    assert s.conversation()["revision"] == 0
    s.send(m["id"], "next", "Hello")
    assert s.end(m["id"])["record_status"] == "ready"


def test_invalid_selection_cannot_create_evidence(tmp_path):
    r = Reader()
    r.invalid = True
    s = service_at(tmp_path, r)
    m = s.start()
    with pytest.raises(TurnFailed):
        s.send(m["id"], "bad", huge())
    assert s.conversation()["revision"] == 0
    assert not any(stage == "interpret" for stage, _ in r.calls)
