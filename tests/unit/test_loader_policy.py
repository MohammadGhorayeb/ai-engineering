import copy
import json

import pytest

from simi.loader import read_sheet, validate_rules
from simi.policy import gate_passes, permissions, validate_interpretation
from simi.schemas import Assessment, Gate, Interpretation, RulePlan
from tests.support import FALLBACK, LAYLA_SHEET, fixture_rules, service_at


def test_yaml_and_json_keep_the_same_source(tmp_path):
    _, _, source = read_sheet(LAYLA_SHEET)
    path = tmp_path / "sheet.json"
    path.write_text(source.model_dump_json())
    assert read_sheet(path)[2] == source


@pytest.mark.parametrize(
    "suffix,text",
    [
        (".yaml", "name: One\nname: Two\n"),
        (".json", '{"name":"One","name":"Two"}'),
        (".yaml", "name: &x [*x]"),
        (".yaml", "!!python/object/apply:os.system ['exit 1']"),
        (".txt", "unsupported"),
    ],
)
def test_invalid_sheet_rejected(tmp_path, suffix, text):
    path = tmp_path / ("bad" + suffix)
    path.write_text(text)
    with pytest.raises(Exception):
        read_sheet(path)


def test_missing_section_rejected(tmp_path):
    _, _, source = read_sheet(LAYLA_SHEET)
    data = source.model_dump()
    del data["knows"]
    path = tmp_path / "bad.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_sheet(path)


def test_extra_source_section_rejected(tmp_path):
    _, _, source = read_sheet(LAYLA_SHEET)
    data = source.model_dump()
    data["execute_me"] = "do something else"
    path = tmp_path / "extra.json"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        read_sheet(path)


def test_blank_source_text_rejected(tmp_path):
    _, _, source = read_sheet(LAYLA_SHEET)
    source.speaks = "   "
    path = tmp_path / "bad.json"
    path.write_text(source.model_dump_json())
    with pytest.raises(ValueError, match="nonempty"):
        read_sheet(path)


def test_rule_quotes_and_private_coverage_are_validated():
    _, _, source = read_sheet(LAYLA_SHEET)
    plan = RulePlan.model_validate(fixture_rules(source.model_dump()))
    validate_rules(source, plan)
    bad = plan.model_copy(deep=True)
    bad.stance.alternatives[0].conditions[0].source_quote = "not in the source"
    with pytest.raises(ValueError, match="quotes"):
        validate_rules(source, bad)
    bad = plan.model_copy(deep=True)
    bad.private.pop()
    with pytest.raises(ValueError, match="Every private"):
        validate_rules(source, bad)


def test_never_share_rule_cannot_be_unlocked():
    _, _, source = read_sheet(LAYLA_SHEET)
    source.keeps_private[0].shares_when = "Never share this fact."
    plan = RulePlan.model_validate(fixture_rules(source.model_dump()))
    with pytest.raises(ValueError, match="never"):
        validate_rules(source, plan)
    plan.private[0].gate.alternatives = []
    validate_rules(source, plan)


def test_gate_and_or_uncertainty():
    def condition(key):
        return {"id": key, "description": key, "source_quote": key, "numeric": None}

    gate = Gate.model_validate(
        {
            "alternatives": [
                {"conditions": [condition("a"), condition("b")]},
                {"conditions": [condition("c")]},
            ]
        }
    )

    def assessments(a, b, c):
        return [
            Assessment(
                condition_id=key,
                status=value,
                evidence_ids=["message"],
                explanation="test",
                participant_quote="test",
                value=None,
                unit=None,
                period=None,
            )
            for key, value in zip("abc", (a, b, c))
        ]

    assert not gate_passes(gate, assessments("satisfied", "unclear", "not_satisfied"))
    assert gate_passes(gate, assessments("satisfied", "satisfied", "not_satisfied"))
    assert gate_passes(gate, assessments("not_satisfied", "not_satisfied", "satisfied"))
    assert not gate_passes(Gate(alternatives=[]), [])


def test_numeric_boundary_and_unit_checked_in_code(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    payload = next(p for stage, p in service.runner.calls if stage == "interpret")
    interpretation = service.runner.run("interpret", Interpretation, payload)
    character = service.character().model_copy(deep=True)
    from simi.schemas import NumericRule

    character.rules.stance.alternatives[0].conditions[0].numeric = NumericRule(
        operator="lte", threshold=10, unit="USD", period="month"
    )
    a = interpretation.assessments[0]
    a.value, a.unit, a.period = 10, "USD", "month"
    validate_interpretation(character, interpretation, payload["state"], payload["messages"])
    a.value = 11
    with pytest.raises(ValueError, match="threshold"):
        validate_interpretation(character, interpretation, payload["state"], payload["messages"])
    a.value, a.unit = 10, "EUR"
    with pytest.raises(ValueError, match="unit"):
        validate_interpretation(character, interpretation, payload["state"], payload["messages"])


def test_permission_is_not_sticky_after_withdrawal(tmp_path):
    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK)
    payload = next(p for stage, p in service.runner.calls if stage == "interpret")
    interpretation = service.runner.run("interpret", Interpretation, payload)
    interpretation.assessments[0].status = "unclear"
    interpretation.assessments[1].status = "satisfied"
    interpretation.assessments[1].evidence_ids = [payload["messages"][0]["id"]]
    state = copy.deepcopy(payload["state"])
    assert permissions(service.character(), interpretation, state)["allowed_stance_actions"] == ["maintain"]


def test_sheet_change_requires_new_conversation_id(tmp_path):
    from dataclasses import replace

    service = service_at(tmp_path)
    service.start()
    changed = tmp_path / "changed.yaml"
    changed.write_bytes(LAYLA_SHEET.read_bytes() + b"\n# New version\n")
    service.config = replace(service.config, sheet=changed)
    with pytest.raises(ValueError, match="Sheet changed"):
        service.start()


def test_hybrid_import_handles_changed_name_and_item_counts_without_second_sheet(tmp_path):
    from simi.loader import import_character
    from simi.storage import Store
    from tests.support import ScriptedRunner

    _, _, source = read_sheet(LAYLA_SHEET)
    source.name = "Synthetic import fixture"
    source.knows.append("This extra fact exists only in an offline schema test.")
    source.keeps_private.pop()
    path = tmp_path / "synthetic.json"
    path.write_text(source.model_dump_json())
    runner = ScriptedRunner()
    store = Store(tmp_path / "import.sqlite3")
    imported = import_character(path, store, runner)
    assert imported.source.name == "Synthetic import fixture"
    assert len(imported.source.keeps_private) == 1
    assert len(imported.rules.private) == 1
    assert [stage for stage, _ in runner.calls] == ["normalize", "verify_rules"]
    assert import_character(path, store, runner) == imported
    assert len(runner.calls) == 2


def test_non_qualifying_reasons_are_preserved_without_becoming_prerequisites(tmp_path):
    from simi.schemas import NonQualifyingReason, all_conditions
    from tests.support import TRAINING

    service = service_at(tmp_path)
    meeting = service.start()
    service.send(meeting["id"], "one", FALLBACK + " " + TRAINING)
    character = service.character()
    character.rules.non_qualifying_reasons = [
        NonQualifyingReason(
            description="A deadline alone is not a reason to move.",
            source_quote="A deadline alone is insufficient",
        )
    ]
    validate_rules(character.source, character.rules)
    assert len(all_conditions(character.rules)) == 4
    payload = next(p for stage, p in service.runner.calls if stage == "interpret")
    interpretation = service.runner.run("interpret", Interpretation, payload)
    assert "move" in permissions(character, interpretation, payload["state"])["allowed_stance_actions"]
    character.rules.non_qualifying_reasons[0].source_quote = "Not in the sheet"
    with pytest.raises(ValueError, match="quote"):
        validate_rules(character.source, character.rules)


def test_normalizer_upgrade_preserves_pinned_v1_conversation(tmp_path):
    from simi.schemas import Character

    service = service_at(tmp_path)
    version, raw, source = read_sheet(LAYLA_SHEET, normalizer_version="hybrid-v1")
    character = Character(
        version=version,
        source=source,
        rules=RulePlan.model_validate(fixture_rules(source.model_dump())),
        normalizer_version="hybrid-v1",
    )
    service.store.save_character(character, raw)
    service.store.create_conversation(service.config.conversation_id, character, "alex", "Alex")
    old_json = character.model_dump()
    del old_json["rules"]["non_qualifying_reasons"]
    with service.store.connect() as db:
        db.execute(
            "UPDATE character_versions SET normalized_json=? WHERE version=?", (json.dumps(old_json), version)
        )
    service.start()
    assert service.character().version == version
    assert service.character().normalizer_version == "hybrid-v1"
    assert service.runner.calls == []
