import argparse
import importlib
import inspect
import logging
import sys
from pathlib import Path

from xemutest import Environment, TestBase, ci, report
from xemutest.failure_filter import (
    UNKNOWN_TEST_CLASS_MESSAGE,
    UNUSED_BY_TEST_CLASS_MESSAGE,
    stale_status,
)
from xemutest.test_base import (
    TestResult,
    TestStatus,
    describe_exception,
    load_failure_filters,
)

log = logging.getLogger(__name__)


def _check_failure_filter_test_names(
    failure_filter_path: Path | None,
    all_test_names: set[str],
    tests_ignoring_failure_filter: set[str],
    *,
    warn_on_stale: bool,
) -> list[TestResult]:
    """Returns results for failure filter entries of tests that do not use them."""
    status = stale_status(warn_on_stale=warn_on_stale)
    results = []
    for test_name in load_failure_filters(failure_filter_path):
        if test_name not in all_test_names:
            message = UNKNOWN_TEST_CLASS_MESSAGE
        elif test_name in tests_ignoring_failure_filter:
            message = UNUSED_BY_TEST_CLASS_MESSAGE
        else:
            continue
        results.append(
            TestResult(
                name=f"Failure filter: {test_name}", status=status, message=message
            )
        )
    return results


def main():
    ap = argparse.ArgumentParser(
        epilog=(
            f"Exit status: {report.EXIT_OK} if every test passed,"
            f" {report.EXIT_TEST_FAILURES} if any test failed,"
            f" {report.EXIT_HARNESS_ERROR} if the harness could not collect results"
            " for any test (e.g., xemu timed out or produced no results file)."
        )
    )
    ap.add_argument("xemu", help="Path to the xemu binary")
    ap.add_argument("private", help="Path to private data files")
    ap.add_argument("results", help="Path to directory where results should go")
    ap.add_argument("--data", help="Path to test data directory")
    ap.add_argument("--ffmpeg", help="Path to the ffmpeg binary")

    ap.add_argument(
        "--no-mcpx",
        action="store_true",
        help="Suppress the requirement for an MCPX boot ROM (e.g. when using Roswell BIOS)",
    )
    ap.add_argument(
        "--sysram", type=int, default=64, choices=[64, 128], help="Guest RAM size"
    )
    ap.add_argument(
        "--no-hard-fpu",
        action="store_true",
        help="Disable xemu hardware-accelerated FPU",
    )
    ap.add_argument(
        "--only",
        action="append",
        default=[],
        help="Specify the specific tests to run (may be specified multiple times)",
    )
    ap.add_argument(
        "--failure-filter",
        help=(
            "Path to JSON test failure filter. Failures that match entries in this file will be listed as a warning "
            "rather than a failure. Tests that pass unexpectedly will be treated as a failure, as will entries "
            "that do not match any reported result."
        ),
    )
    ap.add_argument(
        "--warn-on-stale-failure-filter",
        action="store_true",
        help="Report failure filter entries that do not match any reported result as a warning instead of a failure.",
    )
    ap.add_argument(
        "--ci-summary-omit-innermost-passed-subtests",
        action="store_true",
        help="Omit 'Passed' results from the innermost level of subtests from the GitHub summary table.",
    )
    ap.add_argument(
        "-v", "--verbose", action="store_true", help="Print verbose logging information"
    )
    args = ap.parse_args()

    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO)
    logging.getLogger("pyfatx").setLevel(logging.WARNING)

    this_dir = Path(__file__).resolve().parent
    xemu_path = Path(args.xemu).expanduser().resolve()
    private_path = Path(args.private).expanduser().resolve()
    test_data_root = (
        Path(args.data).expanduser().resolve() if args.data else (this_dir / "data")
    )
    ffmpeg_path = Path(args.ffmpeg).expanduser().resolve() if args.ffmpeg else None
    failure_filter_path = (
        Path(args.failure_filter).expanduser().resolve()
        if args.failure_filter
        else None
    )

    # Validate required paths
    errors = []
    if not xemu_path.is_file():
        errors.append(f"xemu binary not found: {xemu_path}")
    if not private_path.is_dir():
        errors.append(f"Private data directory not found: {private_path}")
    if not test_data_root.is_dir():
        errors.append(f"Test data directory not found: {test_data_root}")
    if ffmpeg_path and not ffmpeg_path.is_file():
        errors.append(f"ffmpeg binary not found: {ffmpeg_path}")
    if failure_filter_path and not failure_filter_path.is_file():
        errors.append(f"Failure filter not found: {failure_filter_path}")
    if errors:
        for error in errors:
            log.error(error)
            ci.error(error)
        sys.exit(report.EXIT_HARNESS_ERROR)

    tests = []
    # All test class names, including any excluded by --only.
    all_test_names = set()

    only_filter = set(args.only) if args.only else None

    tests_dir = this_dir / "tests"
    sys.path.append(str(tests_dir))
    for path in tests_dir.iterdir():
        if not path.name.startswith("test_") or path.suffix != ".py":
            continue

        module = importlib.import_module(path.stem)
        for test_name, test_class in inspect.getmembers(module, inspect.isclass):
            if (
                test_name.startswith("Test")
                and issubclass(test_class, TestBase)
                and test_class is not TestBase
            ):
                all_test_names.add(test_name)
                if only_filter and test_name not in only_filter:
                    continue
                tests.append((test_name, test_class))

    results_root = Path(args.results).expanduser().resolve()
    results_root.mkdir(parents=True, exist_ok=True)

    test_env = Environment(
        private_path,
        xemu_path,
        ffmpeg_path,
        require_mcpx=not args.no_mcpx,
        sysram=args.sysram,
        hard_fpu=not args.no_hard_fpu,
        failure_filter_path=failure_filter_path,
        warn_on_stale_failure_filter=args.warn_on_stale_failure_filter,
    )

    test_results_summary: dict[str, TestResult] = {}
    # Names of tests that ran without a harness error but never looked up their
    # failure filter entries.
    tests_ignoring_failure_filter = set()

    for i, (test_name, test_cls) in enumerate(tests):
        test_results = results_root / test_name
        test_data = test_data_root / test_name
        with ci.log_group(f"Test {i}: {test_name}"):
            try:
                log.info("Test %d - %s: Starting", i, test_name)
                test = test_cls(test_env, test_results, test_data)
                test_result = test.run()
                log.info("Test %d - %s: Finished", i, test_name)
                if (
                    not test.used_failure_filter
                    and test_result.status != TestStatus.ERROR
                ):
                    tests_ignoring_failure_filter.add(test_name)
            except Exception as e:
                log.exception("Test %d - %s: Harness error", i, test_name)
                test_result = TestResult(
                    name=test_name,
                    status=TestStatus.ERROR,
                    message=describe_exception(e),
                )
            test_results_summary[test_name] = test_result
        # Printed outside the group so that the verdict is visible when collapsed.
        report.print_test_verdict(i, test_result)

    all_results = list(test_results_summary.values())
    all_results.extend(
        _check_failure_filter_test_names(
            failure_filter_path,
            all_test_names,
            tests_ignoring_failure_filter,
            warn_on_stale=args.warn_on_stale_failure_filter,
        )
    )
    report.print_final_report(all_results)

    # Write job summary for GitHub Actions
    if ci.is_github_actions():
        summary = ci.JobSummary()
        summary.add_heading("xemu Test Results")
        summary.add_paragraph(f"**Overall: {report.overall_verdict(all_results)}**")

        def format_status(r: TestResult) -> str:
            match r.status:
                case TestStatus.PASSED:
                    return "✅ Passed"
                case TestStatus.FAILED:
                    return "❌ Failed"
                case TestStatus.ERROR:
                    return "💥 Harness error"
                case TestStatus.UNVERIFIED:
                    return "⚠️ Unverified"
                case TestStatus.RUNNING:
                    return "🔄 Running"
                case TestStatus.FAILURE_SUPPRESSED:
                    return "⚠️ Failure suppressed by failure filter"
                case TestStatus.UNEXPECTED_FILTER_MISMATCH:
                    return "❌ Test state does not match failure filter expectation"
                case TestStatus.EXPECTED_FAILURE_NOT_OBSERVED:
                    return "❌ Expected failure not observed; update the failure filter"
                case TestStatus.EXPECTED_FAILURE_NOT_OBSERVED_WARNING:
                    return "⚠️ Expected failure not observed; update the failure filter"

        def collect_rows(
            test_result: TestResult, parent_path: str = ""
        ) -> list[list[str]]:
            """Recursively collect rows for a test and its subtests."""
            full_name = (
                f"{parent_path}::{test_result.name}"
                if parent_path
                else test_result.name
            )

            if (
                parent_path
                and not test_result.subtests
                and test_result.status == TestStatus.PASSED
                and args.ci_summary_omit_innermost_passed_subtests
            ):
                return []

            rows = [
                [
                    f"[{full_name}]({test_result.location_url})"
                    if test_result.location_url
                    else full_name,
                    format_status(test_result),
                    test_result.duration,
                    test_result.message,
                ]
            ]
            for subtest in test_result.subtests:
                rows.extend(collect_rows(subtest, full_name))
            return rows

        # Build rows including subtests
        rows: list[list[str]] = []
        for test_result in all_results:
            rows.extend(collect_rows(test_result))

        summary.add_table(headers=["Test", "Status", "Duration", "Details"], rows=rows)
        summary.write()

    sys.exit(report.exit_code(all_results))


if __name__ == "__main__":
    main()
