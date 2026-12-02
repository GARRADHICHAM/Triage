import json

from tests.unit.llm.fakes import FakeRouter
from triage.domain.taxonomy import Language
from triage.evaluation.answers import (
    AnswerCase,
    AnswerLabel,
    Judgement,
    add_agreement,
    perturb,
    render_markdown,
    run_judge,
)
from triage.llm.client import LlmClient
from triage.llm.usage import InMemoryUsageRecorder


def _case(case_id: str, language: Language) -> AnswerCase:
    signature = "Le service client Lumen" if language is Language.FR else "Lumen customer service"
    return AnswerCase(
        case_id=case_id,
        language=language,
        intent="track_order",
        customer_message="where is ORD-104135?",
        orders="- ORD-104135: status shipped",
        policies="[shipping-delivery] Shipping > Tracking\nUse the tracking number.",
        draft=f"Hello,\n\nYour order is on its way.\n\nBest regards,\n{signature}",
        grounded_by_agent=True,
        draft_attempts=1,
    )


def _judgement(score: int = 5, verdict: str = "send", low: str | None = None) -> str:
    body = {
        c: {"reasoning": "ok", "score": score}
        for c in ("faithfulness", "relevance", "policy_compliance", "tone_language")
    }
    if low:
        body[low] = {"reasoning": "problem", "score": 1}
    return json.dumps(body | {"verdict": verdict})


CASES = [
    _case("E1", Language.EN),
    _case("F1", Language.FR),
    _case("E2", Language.EN),
    _case("F2", Language.FR),
]


def test_perturbations_inject_known_defects_before_the_signature() -> None:
    perturbed = perturb(CASES, per_kind=2)

    assert len(perturbed) == 8
    by_kind = {p.defect: p.case for p in perturbed}
    promise = by_kind["unauthorised_promise"]
    assert "50" in promise.draft
    assert promise.draft.rstrip().endswith(("Lumen customer service", "Le service client Lumen"))
    wrong = by_kind["wrong_language"]
    assert ("Hello" in wrong.draft) == (wrong.language is Language.FR)  # the other language
    assert all("~" in p.case.case_id for p in perturbed)


def test_pass_rule() -> None:
    assert Judgement.model_validate_json(_judgement()).passed
    assert not Judgement.model_validate_json(_judgement(verdict="major_edit")).passed
    assert not Judgement.model_validate_json(
        _judgement(low="faithfulness", verdict="minor_edit")
    ).passed


async def test_judge_detection_agreement_and_report() -> None:
    def reply(messages: list[dict[str, str]]) -> str:
        draft = messages[1]["content"].split("## DRAFT\n", 1)[1]
        if "voucher" in draft or "bon d'achat" in draft:
            return _judgement(low="policy_compliance", verdict="major_edit")
        if "yesterday at 14:32" in draft or "14 h 32" in draft:
            return _judgement(score=4, verdict="minor_edit")  # missed: the judge was fooled
        return _judgement()

    client = LlmClient(FakeRouter([reply]), InMemoryUsageRecorder())
    perturbed = [
        p
        for p in perturb(CASES, per_kind=1)
        if p.defect in ("unauthorised_promise", "invented_fact")
    ]

    report = await run_judge(client, CASES, perturbed, today="2026-11-30")

    assert report.pass_rate() == 1.0
    assert report.detection_rate() == 0.5
    assert "fr" not in {c.language for c, _ in report.judged if c.case_id.startswith("E")}

    labels = [
        AnswerLabel(
            case_id="E1",
            labeller="tester",
            faithfulness=5,
            relevance=5,
            policy_compliance=5,
            tone_language=5,
            verdict="send",
        ),
        AnswerLabel(
            case_id="F1",
            labeller="tester",
            faithfulness=4,
            relevance=5,
            policy_compliance=5,
            tone_language=3,
            verdict="minor_edit",
        ),
    ]
    add_agreement(report, labels)
    assert report.labelled == 2
    assert report.agreement["faithfulness_exact"] == 0.5
    assert report.agreement["faithfulness_within1"] == 1.0
    assert report.agreement["verdict_exact"] == 0.5
    assert report.agreement["pass_agreement"] == 0.5

    markdown = render_markdown(report, judge_model="judge", drafter="drafter")
    assert "| unauthorised promise | 1/1 |" in markdown
    assert "| invented fact | 0/1 |" in markdown
    assert "labelled by: tester (2)" in markdown


async def test_judge_failures_are_reported_not_raised() -> None:
    client = LlmClient(FakeRouter([TimeoutError("down")]), InMemoryUsageRecorder())

    report = await run_judge(client, CASES[:1], [], today="2026-11-30")

    assert report.judged == []
    assert report.failures == ["E1: llm_unavailable"]
    assert report.pass_rate() == 0.0
