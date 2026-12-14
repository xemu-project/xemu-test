"""Plain-text reporting of test results to the console and CI annotations."""

from __future__ import annotations

from collections import Counter
from typing import TYPE_CHECKING

from xemutest import ci
from xemutest.test_base import STATUS_SEVERITY_ORDER, TestStatus

if TYPE_CHECKING:
    from xemutest.test_base import TestResult

EXIT_OK = 0
EXIT_TEST_FAILURES = 1
# Distinct from argparse's usage error code (2).
EXIT_HARNESS_ERROR = 3

# GitHub shows at most 10 error and 10 warning annotations per step.
_MAX_ANNOTATIONS_PER_LEVEL = 10

_STATUS_LABELS: dict[TestStatus, str] = {
    TestStatus.PASSED: "passed",
    TestStatus.FAILED: "FAILED",
    TestStatus.ERROR: "HARNESS ERROR",
    TestStatus.UNEXPECTED_FILTER_MISMATCH: "FILTER MISMATCH",
    TestStatus.EXPECTED_FAILURE_NOT_OBSERVED: "EXPECTED FAILURE NOT OBSERVED",
    TestStatus.EXPECTED_FAILURE_NOT_OBSERVED_WARNING: "expected failure not observed",
    TestStatus.FAILURE_SUPPRESSED: "failed as expected",
    TestStatus.UNVERIFIED: "unverified",
    TestStatus.RUNNING: "running",
}


def status_label(status: TestStatus) -> str:
    return _STATUS_LABELS.get(status, str(status))


def format_counts(counts: Counter[TestStatus]) -> str:
    return ", ".join(
        f"{counts[status]} {status_label(status)}"
        for status in STATUS_SEVERITY_ORDER
        if counts.get(status)
    )


def leaf_counts(result: TestResult) -> Counter[TestStatus]:
    return Counter(leaf.status for _, leaf in result.iter_leaves())


def _describe(path: str, leaf: TestResult) -> str:
    message = leaf.message.replace("<br>", "; ")
    return f"{path}: {message}" if message else path


def print_test_verdict(index: int, result: TestResult) -> None:
    """Prints a one-line verdict for a top-level test."""
    print(
        f"Test {index} - {result.name}: {status_label(result.status)}"
        f" ({format_counts(leaf_counts(result))})",
        flush=True,
    )


def print_final_report(results: list[TestResult]) -> None:
    """Prints totals and every result that needs attention, then annotates CI."""
    test_counts = Counter(result.status for result in results)
    leaf_totals: Counter[TestStatus] = Counter()
    attention: list[tuple[str, TestResult]] = []
    for result in results:
        leaves = list(result.iter_leaves())
        leaf_attention = [
            (path, leaf) for path, leaf in leaves if leaf.status.needs_attention
        ]
        # An exception raised after some subtests were recorded is only described
        # on the top-level result, and may not be reflected in any subtest.
        if (
            result.subtests
            and result.status.needs_attention
            and (result.message or not leaf_attention)
        ):
            attention.append((result.name, result))
        for _, leaf in leaves:
            leaf_totals[leaf.status] += 1
        attention.extend(leaf_attention)

    attention.sort(key=lambda item: item[1].status.severity)

    lines = [
        "",
        "=" * 80,
        f"Overall: {overall_verdict(results)}",
        f"Tests: {format_counts(test_counts)}",
        f"Checks: {format_counts(leaf_totals)}",
    ]
    if attention:
        lines.append("")
        lines.append("Results needing attention:")
        lines.extend(
            f"  [{status_label(leaf.status)}] {_describe(path, leaf)}"
            for path, leaf in attention
        )
    lines.append("=" * 80)
    print("\n".join(lines), flush=True)

    _annotate(attention)


def _annotate(attention: list[tuple[str, TestResult]]) -> None:
    """Emits one annotation per top-level test and status.

    Grouping keeps one test with many failures from using up the per-step
    annotation limit and hiding problems in other tests.
    """
    groups: dict[tuple[str, TestStatus], list[tuple[str, TestResult]]] = {}
    for path, leaf in attention:
        test_name = path.split("::", 1)[0]
        groups.setdefault((test_name, leaf.status), []).append((path, leaf))

    errors = [(key, items) for key, items in groups.items() if key[1].is_failure]
    warnings = [(key, items) for key, items in groups.items() if key[1].is_warning]
    for level_groups, emit in ((errors, ci.error), (warnings, ci.warning)):
        shown = level_groups
        if len(level_groups) > _MAX_ANNOTATIONS_PER_LEVEL:
            # Leave room for the "more not shown" annotation.
            shown = level_groups[: _MAX_ANNOTATIONS_PER_LEVEL - 1]
        for (test_name, status), items in shown:
            message = _describe(*items[0])
            if len(items) > 1:
                message = f"First of {len(items)}: {message}"
            emit(message, title=f"{test_name}: {len(items)} {status_label(status)}")
        hidden = len(level_groups) - len(shown)
        if hidden:
            emit(
                "See the end of the test step log or the job summary.",
                title=f"{hidden} more groups not shown",
            )


def overall_verdict(results: list[TestResult]) -> str:
    statuses = {result.status for result in results}
    if TestStatus.ERROR in statuses:
        return "HARNESS ERROR (some results could not be collected)"
    if any(status.is_failure for status in statuses):
        return "FAILED"
    if any(status.is_warning for status in statuses):
        return "PASSED with warnings"
    return "PASSED"


def exit_code(results: list[TestResult]) -> int:
    statuses = {result.status for result in results}
    if TestStatus.ERROR in statuses:
        return EXIT_HARNESS_ERROR
    if any(status.is_failure for status in statuses):
        return EXIT_TEST_FAILURES
    return EXIT_OK
