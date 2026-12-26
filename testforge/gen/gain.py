"""Coverage-only marginal value for method C; mutation is explicitly unavailable."""

from testforge.analysis.baseline import FunctionCoverage
from testforge.analysis.scanner import FunctionRef
from testforge.exec.sandbox import ExecutionResult


def coverage_gain(
    function: FunctionRef, baseline: FunctionCoverage, execution: ExecutionResult
) -> tuple[list[int], list[tuple[int, int]]]:
    """Compare stable line/branch identities rather than percentage differences."""
    data = execution.coverage.get("files", {}).get(function.file_path, {})
    owned = set(function.owned_lines)
    lines = owned.intersection(data.get("executed_lines", [])) - set(baseline.covered_lines)
    branches = {tuple(b) for b in data.get("executed_branches", []) if b[0] in owned}
    return sorted(lines), sorted(branches - set(baseline.covered_branches))
