"""Shared deterministic selected-test rule for every comparison method."""


def select_tests(
    all_tests: list[str], covering: list[str], generated: list[str], module_files: list[str]
) -> tuple[str, ...]:
    """Prefer coverage IDs, then module files, then full collection."""
    known = set(all_tests)
    base = sorted(set(covering) & known)
    if not base:
        base = [node for node in all_tests if node.split("::")[0] in module_files]
    if not base:
        base = list(all_tests)
    return tuple(dict.fromkeys([*base, *sorted(generated)]))
