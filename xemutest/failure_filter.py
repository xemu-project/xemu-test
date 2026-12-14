"""Matches test events against a suite's expected failures."""

from __future__ import annotations

from typing import Any

from xemutest.test_base import TestStatus

EVENT_LEVEL_TO_STATUS: dict[str, TestStatus] = {
    "pass": TestStatus.PASSED,
    "fail": TestStatus.FAILED,
}

STALE_ENTRY_MESSAGE = (
    "Failure filter expects this failure, but it was not reported. If the"
    " failure was fixed, remove the entry from the failure filter."
)
STALE_TEST_MESSAGE = (
    "Failure filter has entries for this test, but the test did not run."
    " If the test was renamed or removed, update the failure filter."
)
UNKNOWN_TEST_CLASS_MESSAGE = (
    "Failure filter has entries for this test class, but no such test exists."
    " If the test was renamed or removed, update the failure filter."
)
UNUSED_BY_TEST_CLASS_MESSAGE = (
    "Failure filter has entries for this test class, but the test does not"
    " apply failure filters. Remove the entries from the failure filter."
)


def stale_status(*, warn_on_stale: bool) -> TestStatus:
    if warn_on_stale:
        return TestStatus.EXPECTED_FAILURE_NOT_OBSERVED_WARNING
    return TestStatus.EXPECTED_FAILURE_NOT_OBSERVED


class FailureFilter:
    """Filters results for a test suite and tracks which entries were used."""

    def __init__(
        self, expected_failures: dict[str, list[Any]], *, warn_on_stale: bool
    ) -> None:
        # Map of test name to {event key: expected level}.
        self.expected_failures: dict[str, dict[str, str]] = {}
        self.stale_status = stale_status(warn_on_stale=warn_on_stale)
        self._observed: dict[str, set[str]] = {}

        if not expected_failures:
            return

        # For convenience, the filter entries associated with this suite are expressed as raw results.
        # Convert the {test: list[states]} to {test: {message: expected_state}}

        for test_key, event_filters in expected_failures.items():
            test_filter = {}
            for event_filter in event_filters:
                scope_name = event_filter.get("scope")
                if not scope_name:
                    test_filter[event_filter["message"]] = event_filter["level"]
                    continue

                # Flatten scoped events.
                if event_filter.get("events") is None:
                    msg = f"Scoped failure filter missing events container. {expected_failures}"
                    raise ValueError(msg)

                for item in event_filter["events"]:
                    event_key = item["message"]
                    test_filter[f"{scope_name}::{event_key}"] = item["level"]

            self.expected_failures[test_key] = test_filter

    def check(
        self, test_name: str, event_key: str, status: TestStatus
    ) -> tuple[TestStatus, str]:
        events = self.expected_failures.get(test_name, {})

        expected = events.get(event_key)
        if expected is None:
            return status, ""

        self._observed.setdefault(test_name, set()).add(event_key)

        expected_status = EVENT_LEVEL_TO_STATUS.get(str(expected))
        if status != expected_status:
            return (
                TestStatus.UNEXPECTED_FILTER_MISMATCH,
                f"Failure filter expected {expected} but status was {status}",
            )

        if status == TestStatus.FAILED:
            return TestStatus.FAILURE_SUPPRESSED, "Failure filter applied"

        return status, ""

    def unobserved_events(self, test_name: str) -> list[str]:
        """Returns the filter entries for `test_name` that no event matched."""
        observed = self._observed.get(test_name, set())
        return [
            key
            for key in self.expected_failures.get(test_name, {})
            if key not in observed
        ]

    def unobserved_tests(self, test_names: set[str]) -> list[str]:
        """Returns the filtered tests that are not in `test_names`."""
        return [name for name in self.expected_failures if name not in test_names]
