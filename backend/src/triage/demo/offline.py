"""Offline LLM: deterministic, keyless stand-in for the provider (CI end-to-end tests, demos).

It answers each pipeline step by its *purpose* (passed by ``LlmClient`` in ``metadata``):
screening always allows, classification uses keywords, drafts quote the first retrieved
policy, the grounding check passes. Replies are marked "[offline mode]". It never runs in
staging or production (see ``Settings``).
"""

import json
import re
from types import SimpleNamespace
from typing import Any, Final

_INTENT_KEYWORDS: Final = (
    (("refund", "rembours", "money back"), "get_refund"),
    (("cancel", "annul"), "cancel_order"),
    (("invoice", "bill", "factur"), "get_invoice"),
    (("password", "mot de passe", "mdp", "login"), "recover_password"),
    (("deliver", "livrai", "parcel", "colis", "where is", "où est"), "track_order"),
    (("payment", "paiement", "charged", "débit"), "payment_issue"),
    (("newsletter",), "newsletter_subscription"),
    (("complain", "réclamation", "plainte"), "complaint"),
)
_POLICY: Final = re.compile(r"\[([a-z0-9-]+)\] ([^\n]+)\n(.+?)(?:\n\n|\Z)", re.S)


def _customer_text(messages: list[dict[str, Any]]) -> str:
    return str(messages[-1]["content"]).lower()


def _classify(text: str) -> dict[str, Any]:
    intent = next(
        (name for keys, name in _INTENT_KEYWORDS if any(k in text for k in keys)),
        "contact_customer_service",
    )
    return {"intent": intent, "urgency": "medium", "confidence": 0.5}


def _draft(messages: list[dict[str, Any]]) -> dict[str, Any]:
    french = "Write in French" in str(messages[0]["content"])
    user = str(messages[1]["content"])
    policy = _POLICY.search(user.split("## POLICIES", 1)[-1])
    doc_id, heading, content = policy.groups() if policy else ("", "", "")
    prose = " ".join(
        line for line in content.splitlines() if line.strip() and not line.startswith("|")
    )
    first_sentence = (prose or heading).split(". ")[0].strip().rstrip(".")
    if french:
        reply = (
            f"Bonjour,\n\n[mode hors ligne] Voici ce que prévoit notre politique « {heading} » : "
            f"{first_sentence}.\n\nCordialement,\nLe service client Lumen"
        )
    else:
        reply = (
            f'Hello,\n\n[offline mode] Here is what our policy "{heading}" says: '
            f"{first_sentence}.\n\nBest regards,\nLumen customer service"
        )
    return {"reply": reply, "sources": [doc_id] if doc_id else [], "order_numbers": []}


class OfflineRouter:
    """Implements the ``CompletionRouter`` protocol without any network call."""

    async def acompletion(self, model: str, messages: list[Any], **kwargs: Any) -> Any:
        purpose = (kwargs.get("metadata") or {}).get("purpose", "")
        match purpose:
            case "guardrail_screening":
                content: Any = {"prompt_injection": False, "in_scope": True}
            case "classification":
                content = _classify(_customer_text(messages))
            case "draft":
                content = _draft(messages)
            case "grounding_check":
                content = {"grounded": True, "unsupported_claims": [], "policy_violations": []}
            case _:
                content = "OK"
        text = content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)
        return SimpleNamespace(
            model="offline",
            choices=[SimpleNamespace(message=SimpleNamespace(content=text))],
            usage=SimpleNamespace(prompt_tokens=0, completion_tokens=0),
        )
