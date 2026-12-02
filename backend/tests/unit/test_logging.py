import json
import logging

import pytest
import structlog

from triage.config import LogFormat
from triage.logging import configure_logging, get_logger


def _last_json_line(output: str) -> dict[str, object]:
    line = output.strip().splitlines()[-1]
    parsed: dict[str, object] = json.loads(line)
    return parsed


def test_json_format_emits_structured_lines_with_context(
    capsys: pytest.CaptureFixture[str],
) -> None:
    configure_logging("INFO", LogFormat.JSON)
    structlog.contextvars.bind_contextvars(request_id="req-123")
    try:
        get_logger("triage.test").info("ticket_classified", category="delivery")
    finally:
        structlog.contextvars.clear_contextvars()

    record = _last_json_line(capsys.readouterr().out)
    assert record["event"] == "ticket_classified"
    assert record["category"] == "delivery"
    assert record["request_id"] == "req-123"
    assert record["level"] == "info"
    assert "timestamp" in record


def test_stdlib_loggers_share_the_same_format(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", LogFormat.JSON)

    logging.getLogger("some.library").warning("library says %s", "hi")

    record = _last_json_line(capsys.readouterr().out)
    assert record["event"] == "library says hi"
    assert record["logger"] == "some.library"


def test_respects_level(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("WARNING", LogFormat.JSON)

    get_logger("triage.test").info("hidden")

    assert "hidden" not in capsys.readouterr().out


def test_reconfiguring_does_not_duplicate_handlers() -> None:
    configure_logging("INFO", LogFormat.JSON)
    configure_logging("INFO", LogFormat.CONSOLE)

    ours = [h for h in logging.getLogger().handlers if h.get_name() == "triage"]
    assert len(ours) == 1
