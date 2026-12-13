"""Hybrid import: deterministic source parsing + model-extracted, validated rules."""

import hashlib
import json
import re
from pathlib import Path

import yaml

from simi.schemas import Character, RecordReview, RuleExtraction, RulePlan, SourceSheet

NORMALIZER_VERSION = "hybrid-v4"
MAX_SHEET_BYTES = 64_000


def unique_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"Duplicate sheet field: {key}")
        value[key] = item
    return value


class UniqueLoader(yaml.SafeLoader):
    pass


def construct_mapping(loader, node, deep=False):
    return unique_pairs(
        (loader.construct_object(k, deep=deep), loader.construct_object(v, deep=deep)) for k, v in node.value
    )


UniqueLoader.add_constructor(yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping)


def read_sheet(path: Path, normalizer_version=NORMALIZER_VERSION) -> tuple[str, str, SourceSheet]:
    raw = path.read_bytes()
    if len(raw) > MAX_SHEET_BYTES:
        raise ValueError("Sheet exceeds the supported 64 KB size.")
    text = raw.decode("utf-8-sig")
    if path.suffix.lower() == ".json":
        data = json.loads(text, object_pairs_hook=unique_pairs)
    elif path.suffix.lower() in {".yaml", ".yml"}:
        # Reject aliases: recursive/expanding structures are unnecessary for role sheets.
        if any(isinstance(token, yaml.tokens.AliasToken) for token in yaml.scan(text)):
            raise ValueError("YAML aliases are not supported.")
        data = yaml.load(text, Loader=UniqueLoader)
    else:
        raise ValueError("Supported character sheet formats are YAML and JSON.")
    source = SourceSheet.model_validate(data)
    strings = [
        source.name,
        source.who_they_are,
        source.situation,
        source.wants,
        source.sees_the_other_person,
        source.speaks,
        source.stance.position,
        source.stance.moves_when,
        *source.knows,
        *source.does_not_know,
    ]
    strings.extend(value for fact in source.keeps_private for value in (fact.fact, fact.shares_when))
    if any(not x.strip() for x in strings):
        raise ValueError("Source text entries must be nonempty.")
    digest = hashlib.sha256(raw + normalizer_version.encode()).hexdigest()
    return digest, text, source


def explicit_never(text: str) -> bool:
    # A conditional exception still needs a gate. Semantic review checks the scope.
    if re.search(r"\b(unless|except|until|only if|only when|only after|without)\b", text, re.I):
        return False
    return bool(
        re.search(
            r"^\s*(?:never\b|under no circumstances\b)|"
            r"\bnever\s+(?:to\s+)?(?:share|disclose|reveal|tell|mention)\b|"
            r"\b(?:do|does|must|will|shall) not (?:share|disclose|reveal|tell|mention)\b",
            text,
            re.I,
        )
    )


def validate_rules(source: SourceSheet, plan: RulePlan):
    expected = {f"private-{i}" for i in range(1, len(source.keeps_private) + 1)}
    if {p.fact_id for p in plan.private} != expected or len(plan.private) != len(expected):
        raise ValueError("Every private fact needs exactly one source-linked rule.")
    sources = {f"private-{i}": f.shares_when for i, f in enumerate(source.keeps_private, 1)}
    sources["stance"] = source.stance.moves_when
    gates = [("stance", plan.stance), *((p.fact_id, p.gate) for p in plan.private)]
    for reason in plan.non_qualifying_reasons:
        if not reason.description.strip() or not reason.source_quote.strip():
            raise ValueError("Non-qualifying reasons need a description and exact source quote.")
        if reason.source_quote not in source.stance.moves_when:
            raise ValueError("Non-qualifying reasons must quote the source stance rule.")
    seen = set()
    for key, gate in gates:
        rule_text = sources[key]
        if explicit_never(rule_text) and gate.alternatives:
            raise ValueError("An explicit never rule cannot be unlocked.")
        if not gate.alternatives and not explicit_never(rule_text):
            raise ValueError("A conditional rule must not be silently discarded.")
        for clause in gate.alternatives:
            if not clause.conditions:
                raise ValueError("Empty conditions would create an unconditional permission.")
            for c in clause.conditions:
                if not c.id or c.id in seen or not c.description.strip():
                    raise ValueError("Condition identifiers must be unique and descriptions nonempty.")
                if not c.source_quote.strip() or c.source_quote not in rule_text:
                    raise ValueError("Condition quotes must match their original source rule.")
                seen.add(c.id)
                if c.numeric and (not c.numeric.unit.strip() or not c.numeric.period.strip()):
                    raise ValueError("Numeric rules require a unit and period.")


def import_character(path: Path, store, runner) -> Character:
    version, raw, source = read_sheet(path)
    existing = store.character(version)
    if existing:
        return existing
    rule_source = {
        "stance": {"moves_when": source.stance.moves_when},
        "keeps_private": [{"shares_when": fact.shares_when} for fact in source.keeps_private],
    }
    payload = {
        "source": rule_source,
        "private_fact_ids": [f"private-{i}" for i in range(1, len(source.keeps_private) + 1)],
    }
    for attempt in range(2):
        try:
            extraction = runner.run("normalize", RuleExtraction, payload)
            rules = RulePlan.model_validate(extraction.model_dump())
            validate_rules(source, rules)
            check = runner.run(
                "verify_rules",
                RecordReview,
                {
                    "source": rule_source,
                    "candidate": rules.model_dump(),
                },
            )
            if not check.approved or check.issues:
                raise ValueError("Rule coverage review failed. " + " ".join(check.issues))
            break
        except (ValueError, TypeError) as error:
            if attempt:
                raise
            payload["repair"] = str(error)
    character = Character(version=version, source=source, rules=rules, normalizer_version=NORMALIZER_VERSION)
    store.save_character(character, raw)
    return character
