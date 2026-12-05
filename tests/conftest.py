"""Pytest reporting plugin printing per-test-case expectations and TRUE/FALSE verdicts."""

from collections.abc import Generator
from typing import Any

import pytest

MAX_PREVIEW_CHARS = 72


def _truncate_text(raw_text: str) -> str:
    collapsed = " ".join(raw_text.split())
    if len(collapsed) <= MAX_PREVIEW_CHARS:
        return collapsed
    return f"{collapsed[: MAX_PREVIEW_CHARS - 3]}..."


def _format_case_summary(item: pytest.Item) -> tuple[str, str]:
    func_obj = getattr(item, "obj", None)
    doc_text = (getattr(func_obj, "__doc__", None) or "").strip()
    if "->" in doc_text:
        looking_part, expected_part = doc_text.split("->", maxsplit=1)
        looking_for = looking_part.strip()
        expected_text = expected_part.strip()
    elif doc_text:
        looking_for = doc_text
        expected_text = "passes assertions"
    else:
        looking_for = item.name
        expected_text = "passes assertions"

    callspec = getattr(item, "callspec", None)
    if callspec is not None and callspec.params:
        input_bits: list[str] = []
        for key, param_value in callspec.params.items():
            if "expected" in key:
                expected_text = _truncate_text(repr(param_value))
            else:
                input_bits.append(f"{key}={_truncate_text(repr(param_value))}")
        if input_bits:
            looking_for = f"{looking_for} [{', '.join(input_bits)}]"

    return looking_for, expected_text


@pytest.hookimpl(wrapper=True)
def pytest_runtest_makereport(
    item: pytest.Item,
    call: pytest.CallInfo[Any],
) -> Generator[None, pytest.TestReport, pytest.TestReport]:
    report = yield
    if call.when != "call":
        return report

    looking_for, expected_text = _format_case_summary(item)
    reporter = item.config.pluginmanager.get_plugin("terminalreporter")
    if reporter is None:
        return report

    if report.passed:
        reporter.write_line(
            f"\n  [TRUE] {item.nodeid} | Looking for: {looking_for} | Expected: {expected_text}"
        )
    elif report.failed:
        failure_line = _truncate_text(str(call.excinfo.value)) if call.excinfo else "AssertionError"
        reporter.write_line(
            f"\n  [FALSE] {item.nodeid} | Looking for: {looking_for} | "
            f"Expected: {expected_text} | Why failed: {failure_line}"
        )
    return report
