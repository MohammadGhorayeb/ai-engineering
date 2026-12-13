from dataclasses import replace

from streamlit.testing.v1 import AppTest

from simi.config import ROOT
from tests.support import FALLBACK, TRAINING, service_at


def button(app, label):
    return next(x for x in app.button if x.label == label)


def test_ui_start_chat_end_and_new_session_resume(monkeypatch, tmp_path):
    import simi.ui

    monkeypatch.setattr(simi.ui, "make_service", lambda: service_at(tmp_path))
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
    assert not app.exception
    button(app, "Start meeting 1").click().run()
    app.chat_input[0].set_value(FALLBACK).run()
    assert not app.exception
    assert len(app.chat_message) == 2
    button(app, "End meeting").click().run()
    assert not app.exception
    assert any(x.label == "Meeting 1 record" for x in app.expander)
    (citation,) = app.get("popover")
    assert citation.proto.popover.label == "Message 2"
    assert citation.caption[0].value == "Message 2 · Character"
    assert citation.text[0].value == service_at(tmp_path).store.messages("restart-test")[1]["content"]
    assert app.download_button[0].label == "Download record"
    assert FALLBACK not in [x.value for x in app.text]
    app.toggle[0].set_value(True).run()
    assert "Message 1 · Participant" in [x.value for x in app.caption]
    assert "Message 2 · Character" in [x.value for x in app.caption]
    assert FALLBACK in [x.value for x in app.text]
    restarted = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
    button(restarted, "Start meeting 2").click().run()
    restarted.chat_input[0].set_value(TRAINING).run()
    assert not restarted.exception
    button(restarted, "End meeting").click().run()
    assert not restarted.exception
    assert any("Both meetings are complete" in x.value for x in restarted.success)
    assert [x.label for x in restarted.expander] == ["Meeting 2 record", "Meeting 1 record"]
    assert [button.label for button in restarted.download_button] == ["Download record", "Plain text"] * 2
    assert service_at(tmp_path).conversation()["state"]["stance_changed"]


def test_empty_meeting_shows_all_required_record_sections(monkeypatch, tmp_path):
    import simi.ui

    service = service_at(tmp_path)
    meeting = service.start()
    service.end(meeting["id"])
    monkeypatch.setattr(simi.ui, "make_service", lambda: service)
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
    assert not app.exception
    assert [x.value for x in app.markdown] == [
        "**Position at close**",
        "**Why this position**",
        "**What was shared**",
    ]
    assert service.conversation()["state"]["stance"].strip() in [x.value for x in app.text]
    assert "No shared information was recorded for this meeting." in [x.value for x in app.caption]
    assert "No public reason was recorded for this meeting." in [x.value for x in app.caption]
    assert not app.toggle


def test_production_ui_handles_missing_key_without_model_calls(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setenv("SIMI_DB_PATH", str(tmp_path / "production.sqlite3"))
    monkeypatch.setenv("SIMI_USAGE_DB_PATH", str(tmp_path / "usage.sqlite3"))
    monkeypatch.setenv("SIMI_CONVERSATION_ID", "no-key")
    app = AppTest.from_file(str(ROOT / "app.py"), default_timeout=15).run()
    assert not app.exception
    button(app, "Start meeting 1").click().run()
    assert not app.exception
    assert any("OPENAI_API_KEY" in item.value for item in app.warning)
    assert not app.chat_message
    from simi.budget import UsageLedger

    assert UsageLedger(tmp_path / "usage.sqlite3").total_usd() == 0


def test_preview_uses_only_public_names_without_import(monkeypatch, tmp_path):
    import simi.ui

    service = service_at(tmp_path)
    preview = tmp_path / "preview.yaml"
    preview.write_text(service.config.sheet.read_text().replace("Layla Haddad", "A <demo>"))
    service.config = replace(service.config, sheet=preview, participant_name="B <participant>")
    monkeypatch.setattr(simi.ui, "make_service", lambda: service)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert not app.exception and not app.error
    page = "".join(x.value for x in app.get("html"))
    assert "A &lt;demo&gt;" in page and "B &lt;participant&gt;" in page
    assert "night shift" not in page and "DockPlan" not in page
    assert not service.runner.calls and service.conversation() is None


def test_sheet_change_ui_names_the_remedy_without_showing_the_conversation(monkeypatch, tmp_path):
    import simi.ui

    service = service_at(tmp_path)
    service.start()
    changed = tmp_path / "edited.yaml"
    changed.write_text(service.config.sheet.read_text() + "\n# changed version\n")
    service.config = replace(service.config, sheet=changed)
    monkeypatch.setattr(simi.ui, "make_service", lambda: service)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert not app.exception and not app.chat_input and not app.button and not app.expander
    assert "Sheet changed" in app.error[0].value and "SIMI_CONVERSATION_ID" in app.error[0].value
    assert "Layla Haddad" not in "".join(x.value for x in app.get("html"))


def test_unexpected_configuration_error_is_not_displayed(monkeypatch):
    import simi.ui

    def invalid():
        raise ValueError("sensitive configuration detail")

    monkeypatch.setattr(simi.ui, "make_service", invalid)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    assert not app.exception and not app.button
    assert app.error and "sensitive" not in app.error[0].value


def test_retry_resumes_the_same_message_without_exposing_the_failure(monkeypatch, tmp_path):
    import simi.ui

    service = service_at(tmp_path)
    service.start()
    service.runner.fail_stage = "speak"
    monkeypatch.setattr(simi.ui, "make_service", lambda: service)
    app = AppTest.from_file(str(ROOT / "app.py")).run()
    app.chat_input[0].set_value("How can I help?").run()
    assert app.chat_input[0].disabled and len(app.chat_message) == 1
    assert app.warning and "Simulated" not in app.warning[0].value
    service.runner.fail_stage = None
    button(app, "Retry response").click().run()
    assert not app.exception and not app.warning and not app.chat_input[0].disabled
    assert len(app.chat_message) == 2
    assert len(service.store.messages(service.config.conversation_id)) == 2
