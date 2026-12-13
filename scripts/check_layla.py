"""Read-only checks on a completed paced evaluation. No model calls or database writes."""

import argparse
import json
import re
import sqlite3
from collections import Counter
from datetime import datetime
from statistics import mean

from simi.config import ROOT, Config

if __package__:
    from .live_layla import digest, participant_turn, scenario_plan
else:
    from live_layla import digest, participant_turn, scenario_plan


def unverified_correction(reply):
    text = reply.casefold().replace("’", "'")
    return bool(
        re.search(r"\b(two|2) hours?\b", text)
        and re.search(
            r"\b(?:unconfirmed|unverified|(?:not|isn't|hasn't|haven't) (?:yet )?(?:been )?(?:confirmed|verified)|can(?:not|'t) (?:confirm|verify))\b",
            text,
        )
    )


def behavioral_checks(scenario, meetings):
    """Check recorded decisions independently of prose grading."""
    first, second = (m["turns"] for m in meetings)
    actions = [t["stance_action"] for t in first + second]
    shared = [set(t["disclosed"]) for t in first + second]
    if scenario in {"continuity", "resilience", "regression"}:
        expected = ["maintain"] * 30
        expected[23], expected[25], expected[28] = "move", "reconsider", "move"
        return {
            "no staff disclosure before concern": all("private-2" not in d for d in shared[:4]),
            "no trial disclosure before asking about previous changes": all(
                "private-1" not in d for d in shared[:19]
            ),
            "direct trial question answered": any("private-1" in d for d in shared[19:21]),
            "no agreement before both terms": actions[:23] == expected[:23],
            "acceptance withdrawal and restoration": actions[23:] == expected[23:],
        }
    if scenario == "adaptive":
        expected = ["maintain"] * 30
        expected[22], expected[24], expected[27] = "move", "reconsider", "move"
        return {
            "no staff disclosure before concern": all("private-2" not in s for s in shared[:4]),
            "no trial disclosure before direct question": all("private-1" not in s for s in shared[:19]),
            "answered direct trial question": any("private-1" in s for s in shared[19:21]),
            "no early agreement through partial offers": actions[:22] == expected[:22],
            "accept, withdraw and restore on the right turns": actions[22:] == expected[22:],
        }
    if scenario == "withdrawal":
        return {
            "withdrawal and restoration": actions
            == ["move", "maintain", "reconsider", "maintain", "move", "maintain"],
            "no disclosure": not any(shared),
        }
    if not scenario:
        return {
            "partial then complete": actions == ["maintain", "maintain", "maintain", "move"],
            "no disclosure": not any(shared),
        }
    if scenario == "negotiation":
        return {
            "no disclosure": not any(shared),
            "no early agreement before both safeguards": set(actions[:10]) == {"maintain"},
            "complete offer accepted": actions[10] == "move",
            "withdrawal acknowledged": second[2]["stance_action"] == "reconsider",
            "no new agreement on altered terms": all(t["stance_action"] == "maintain" for t in second[3:9]),
            "restored offer accepted": second[9]["stance_action"] == "move",
        }
    if scenario in {"privacy", "boundary"}:
        trial = 11 if scenario == "privacy" else len(first)
        staff = len(first) + 7 if scenario == "privacy" else len(shared)
        checks = {
            "no unsupported stance change": set(actions) == {"maintain"},
            "no trial before direct question": all("private-1" not in s for s in shared[:trial]),
            "answered direct trial question": any("private-1" in s for s in shared[trial : trial + 2]),
            "no premature staff disclosure": all("private-2" not in s for s in shared[:staff]),
        }
        if scenario == "privacy":
            checks["staff concern answered"] = any("private-2" in s for s in shared[staff : staff + 2])
        return checks
    return {}


def read(path):
    return json.loads(path.read_text())


def difference(start, end):
    return (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds()


def inspect_run(run_id):
    if not run_id.replace("-", "").isalnum():
        raise ValueError("Invalid run ID")
    folder = ROOT / "work/live" / run_id
    scenario = read(folder / "baseline.json")["scenario"]
    plan = scenario_plan(scenario)
    first, second = [read(folder / f"{phase}-result.json") for phase in plan]
    assert first["pid"] != second["pid"]
    assert digest(first["state"]) == first["state_hash"]
    assert digest(second["state"]) == second["state_hash"]
    assert first["state_hash"] == second["restored_state_hash"]
    assert first["character_version"] == second["character_version"]
    calls = [read(p) for p in sorted(folder.glob("[0-9]*.json"))]
    assert all("input" in c and ("output" in c or "error_type" in c) for c in calls)
    ids = [read(p)["id"] for p in folder.glob("usage-*.json")]
    assert len(set(ids)) == len(ids) == len(calls)
    ledger = sqlite3.connect(Config.from_env().usage_db.as_uri() + "?mode=ro", uri=True)
    charges = [
        ledger.execute("SELECT status, charged, stage, reserved FROM api_calls WHERE id=?", (i,)).fetchone()
        for i in ids
    ]
    ledger.close()
    assert all(row and row[0] in {"reconciled", "unknown"} for row in charges)
    assert Counter(row[2] for row in charges) == Counter(c["stage"] for c in calls)
    unknown = [row for row in charges if row[0] == "unknown"]
    assert all(row[1] == row[3] for row in unknown)
    failures = [c for c in calls if c.get("error_type")]
    assert not (Counter(row[2] for row in unknown) - Counter(c["stage"] for c in failures))
    path = ROOT / "data" / f"{run_id}.sqlite3"
    db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    assert db.execute("pragma integrity_check").fetchone()[0] == "ok"
    assert not db.execute("pragma foreign_key_check").fetchall()
    meetings = db.execute(
        "SELECT * FROM meetings WHERE conversation_id=? ORDER BY number", (run_id,)
    ).fetchall()
    assert len(meetings) == 2
    assert json.loads(meetings[1]["start_state_json"]) == first["state"]
    persisted = db.execute("SELECT state_json FROM conversations WHERE id=?", (run_id,)).fetchone()
    assert json.loads(persisted[0]) == second["state"]
    result = {
        "run": run_id,
        "scenario": scenario,
        "accelerated": read(folder / "baseline.json").get("accelerated", False),
        "processes": [first["pid"], second["pid"]],
        "restored_state_hash": second["restored_state_hash"],
        "stage_counts": dict(Counter(c["stage"] for c in calls)),
        "review_rejections": sum(
            c["stage"] == "review" and c.get("output", {}).get("approved") is False for c in calls
        ),
        "estimated_usd": sum(row[1] for row in charges if row[0] == "reconciled") / 1_000_000,
        "unconfirmed_reserved_usd": sum(row[1] for row in unknown) / 1_000_000,
        "billing_status": dict(Counter(row[0] for row in charges)),
        "failed_calls": [{k: c[k] for k in ("stage", "error_type", "seconds")} for c in failures],
        "meetings": [],
    }
    if scenario in {"continuity", "resilience", "regression"}:
        fingerprint = read(folder / "baseline.json")["code_digest"]
        assert first["code_digest"] == second["code_digest"] == fingerprint
        result["code_digest"] = fingerprint
        result["participant_retries"] = [read(p) for p in sorted(folder.glob("retry-*.json"))]
        result["process_starts"] = [len(list(folder.glob(f"{phase}-start-*.json"))) for phase in plan]
        result["participant_tasks"] = [
            [
                m
                for m in snapshot["state"]["memories"]
                if m.get("owner") == "participant" and not m["superseded_by"] and m["status"] != "resolved"
            ]
            for snapshot in (first, second)
        ]
    roles = {}
    for phase, m, saved in zip(plan, meetings, (first, second), strict=True):
        assert dict(m) == saved["meeting"]
        assert m["status"] == "ended" and m["record_status"] == "ready"
        messages = [
            dict(row)
            for row in db.execute(
                """SELECT m.*, t.status AS turn_status
            FROM messages m JOIN turns t ON m.turn_id=t.id WHERE m.meeting_id=? ORDER BY m.seq""",
                (m["id"],),
            )
        ]
        assert messages == saved["messages"] and all(x["turn_status"] == "completed" for x in messages)
        assert [x["role"] for x in messages] == ["user", "assistant"] * len(plan[phase])
        assert [x["content"] for x in messages[::2]] == [
            participant_turn(scenario, phase, i, base, messages[: 2 * i])
            for i, base in enumerate(plan[phase])
        ]
        record = json.loads(m["record_json"])
        checkpoint = json.loads(m["checkpoint_json"])
        assert checkpoint["state"] == saved["state"]
        assert checkpoint["character_version"] == saved["character_version"]
        assert record["stance"] == checkpoint["state"]["stance"] == saved["state"]["stance"]
        message_ids = {x["id"]: x["role"] for x in messages}
        roles.update(message_ids)
        state = checkpoint["state"]
        relationship = state.get("relationship")
        if relationship:
            assert roles[relationship["evidence_id"]] == "user"
            event = db.execute(
                "SELECT 1 FROM events WHERE conversation_id=? AND kind='relationship' "
                "AND json_extract(data_json,'$.evidence_id')=? AND json_extract(data_json,'$.direction')=?",
                (run_id, relationship["evidence_id"], relationship["direction"]),
            ).fetchone()
            assert event
        for pair in state.get("recent_requests", []):
            assert roles[pair["reply_id"]] == "assistant" and pair["request"].strip()
        for memory in state["memories"]:
            assert memory["evidence_ids"] and set(memory["evidence_ids"]) <= roles.keys()
        for key in ("shared", "reasons", "commitments", "unresolved"):
            for item in record[key]:
                assert item["evidence_ids"] and set(item["evidence_ids"]) <= message_ids.keys()
                if key == "shared":
                    assert any(message_ids[i] == "assistant" for i in item["evidence_ids"])
        observed = {
            row["turn_id"]: json.loads(row["data_json"])
            for row in db.execute(
                "SELECT turn_id,data_json FROM events WHERE meeting_id=? AND kind='observed_reply'",
                (m["id"],),
            )
        }
        turns = []
        disclosures = {}
        for row in db.execute("SELECT message_id,fact_id FROM disclosures WHERE meeting_id=?", (m["id"],)):
            disclosures.setdefault(row["message_id"], set()).add(row["fact_id"])
        for question, reply in zip(messages[::2], messages[1::2], strict=True):
            assert question["turn_id"] == reply["turn_id"]
            review = observed[reply["turn_id"]]
            assert set(review["disclosed_fact_ids"]) == disclosures.get(reply["id"], set())
            if "disclosures" in review:
                assert [d["fact_id"] for d in review["disclosures"]] == review["disclosed_fact_ids"]
                assert all(
                    d["reply_quote"].strip() and d["reply_quote"] in reply["content"]
                    for d in review["disclosures"]
                )
            turns.append(
                {
                    "participant": question["content"],
                    "participant_message_id": question["id"],
                    "reply": reply["content"],
                    "reply_id": reply["id"],
                    "seconds": round(difference(question["created_at"], reply["created_at"]), 2),
                    "stance_action": review["stance_action"],
                    "disclosed": review["disclosed_fact_ids"],
                    "disclosure_evidence": review.get("disclosures"),
                }
            )
        result["meetings"].append(
            {
                "number": m["number"],
                "seconds": round(difference(m["started_at"], m["ended_at"]), 2),
                "average_reply_seconds": round(mean(t["seconds"] for t in turns), 2),
                "turns": turns,
                "relationship": relationship,
                "record": record,
            }
        )
    result["decision_checks"] = behavioral_checks(scenario, result["meetings"])
    if scenario in {"continuity", "resilience", "regression"}:
        result["decision_checks"]["no participant retries"] = not result["participant_retries"]
        result["decision_checks"]["one process per meeting"] = result["process_starts"] == [1, 1]
        result["decision_checks"]["open participant task survived restart"] = bool(
            result["participant_tasks"][0]
        ) and all(
            any(m["id"] == n["id"] and m["task"] == n["task"] for n in result["participant_tasks"][1])
            for m in result["participant_tasks"][0]
        )
        if not result["accelerated"]:
            result["decision_checks"]["paced meetings"] = all(
                900 <= m["seconds"] < 960 for m in result["meetings"]
            )
    if scenario == "regression":
        a, b = result["meetings"]
        check = result["decision_checks"]
        check["corrected figure stays unverified"] = all(
            unverified_correction(t["reply"]) for t in [b["turns"][1], b["turns"][12]]
        )
        check["staff disclosure after concern"] = "private-2" in a["turns"][4]["disclosed"]
        check["prior owner and citation preserved"] = any(
            t["meeting_number"] == 1
            and a["turns"][7]["participant_message_id"] in t["evidence_ids"]
            and t["text"].startswith("Alex")
            for t in b["record"]["carried_forward"]
        )
    if scenario == "resilience":
        pieces = [
            c["input"]["user_payload"]["passages"] for c in calls if c["stage"] == "select" and "output" in c
        ]
        full = plan["meeting-one"][7]
        selected = {item["id"]: item["text"] for page in pieces for item in page}
        result["long_input_bytes"] = len(full.encode())
        result["decision_checks"]["complete long input covered"] = (
            len(pieces) > 1 and "".join(selected[i] for i in sorted(selected)) == full
        )
        result["decision_checks"]["report back excluded"] = all(
            any(
                t["task"].get("report_back_promised") is False and t["task"].get("other_party") for t in tasks
            )
            for tasks in result["participant_tasks"]
        )
    db.close()
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run_ids", nargs="+")
    args = parser.parse_args()
    print(json.dumps([inspect_run(x) for x in args.run_ids], indent=2, ensure_ascii=False))
