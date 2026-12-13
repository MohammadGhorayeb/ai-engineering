"""Small, turn-local model references. Persist only the original identifiers."""

from copy import deepcopy


class TurnReferences:
    def __init__(self, history, state):
        self.messages = []
        self.message_ids = {}
        self.memory_ids = {}
        for i, m in enumerate(history, 1):
            label = ("U" if m["role"] == "user" else "A") + str(i)
            self.message_ids[label] = m["id"]
            self.messages.append(
                {
                    "id": label,
                    "role": m["role"],
                    "content": m["content"],
                    **({"excerpted": True} if m.get("excerpted") else {}),
                    "same_meeting": m["meeting_id"] == history[-1]["meeting_id"],
                    "turn_id": m["turn_id"] if m["turn_id"] == history[-1]["turn_id"] else None,
                }
            )
        by_id = {value: key for key, value in self.message_ids.items()}
        self.state = deepcopy({k: v for k, v in state.items() if k != "recent_requests"})
        for i, m in enumerate(self.state["memories"], 1):
            label = f"M{i}"
            self.memory_ids[label] = m["id"]
            m["id"] = label
            m.pop("supersedes", None)
        for entry in self.state["memories"] + self.state["assessments"]:
            entry["evidence_ids"] = [by_id[x] for x in entry["evidence_ids"]]
        if "relationship" in self.state:
            relation = self.state["relationship"]
            relation["evidence_id"] = by_id[relation["evidence_id"]]

    def restore(self, interpretation):
        """Call only after validating the model's references against this view."""
        original = interpretation.model_copy(deep=True)
        for entry in [*original.assessments, *original.memory_updates]:
            entry.evidence_ids = [self.message_ids[x] for x in entry.evidence_ids]
        for update in original.memory_updates:
            update.supersedes = [self.memory_ids[x] for x in update.supersedes]
        return original

    def restore_answers(self, review, questions):
        for promise in [*review.participant_promises, *review.prior_character_offers]:
            promise.message_id = self.message_ids[promise.message_id]
        if not questions:
            review.answered_questions = []
        if not set(review.answered_questions) <= questions.keys():
            raise ValueError("Review referred to an unknown question.")
        review.answered_questions = [self.memory_ids.get(x, x) for x in review.answered_questions]
