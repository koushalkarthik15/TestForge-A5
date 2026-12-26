"""Pinned mutmut 3.8.1 native generation and exact-ID fork execution."""

import json
import math
import os
import subprocess
from pathlib import Path


def main():
    request = json.loads(Path("/work/mutmut-request.json").read_text())
    file = request["file"]
    root = Path("/work/native-mutmut")
    root.mkdir(exist_ok=True)
    os.chdir(root)
    path = Path(file)
    path.parent.mkdir(parents=True, exist_ok=True)
    source = Path("/work/repo", file).read_text()
    path.write_text(source)
    timeout = request.get("timeout_s", 120)
    Path("setup.cfg").write_text(
        f"[mutmut]\nsource_paths = {file}\n"
        f"timeout_constant = {timeout + 60}\ntimeout_multiplier = 1\n"
    )
    import libcst as cst
    from mutmut.__main__ import create_mutants_for_file
    from mutmut.configuration import reset_config
    from mutmut.mutation.data import SourceFileMutationData
    from mutmut.mutation.diff_apply import get_diff_for_mutant, read_functions_from_index
    from mutmut.runners.harness import TestRunner
    from mutmut.state import state
    from mutmut.utils.format_utils import orig_function_and_class_names_from_key
    from mutmut.workers.isolation import ForkRunner

    reset_config()

    def apply_exact(mutant_name):
        function_name, class_name = orig_function_and_class_names_from_key(mutant_name)
        functions = read_functions_from_index(mutant_name, file)
        if functions is None:
            raise RuntimeError("mutmut exact-ID source index is missing")
        module = cst.parse_module(source)

        class Locate(cst.CSTVisitor):
            def __init__(self):
                self.classes = []
                self.matches = []

            def visit_ClassDef(self, node):
                self.classes.append(node.name.value)

            def leave_ClassDef(self, node):
                self.classes.pop()

            def visit_FunctionDef(self, node):
                if (
                    node.name.value == function_name
                    and (".".join(self.classes) or None) == class_name
                ):
                    self.matches.append(node)
                return False

        locator = Locate()
        module.visit(locator)
        if len(locator.matches) != 1:
            raise RuntimeError("mutmut exact-ID function identity is ambiguous")
        path.write_text(module.deep_replace(locator.matches[0], functions[1]).code)

    if request["action"] == "discover":
        output = Path("mutants") / file
        output.parent.mkdir(parents=True, exist_ok=True)
        result = create_mutants_for_file(path, output)
        if result.error:
            raise result.error
        data = SourceFileMutationData(path=file)
        data.load()
        rows = []
        for index, key in enumerate(data.exit_code_by_key):
            try:
                apply_exact(key)
                mutated = path.read_text()
                rows.append(
                    dict(
                        operator=key,
                        occurrence=index,
                        start=1,
                        end=len(source.splitlines()),
                        mutated=mutated,
                        native_diff=get_diff_for_mutant(key, path=file),
                    )
                )
            finally:
                path.write_text(source)
        Path("/work/discovered.json").write_text(json.dumps(rows))
    else:
        Path("/work/mutmut-output.txt").unlink(missing_ok=True)
        Path("/work/mutmut-result.json").unlink(missing_ok=True)
        key = request["native_id"]
        data = SourceFileMutationData(path=file)
        data.load()
        if key not in data.exit_code_by_key:
            raise ValueError("Unknown exact mutant ID")

        class WrapperRunner(TestRunner):
            def run_tests(self, *, mutant_name, tests):
                apply_exact(mutant_name)
                mutated = path.read_text()
                if mutated != request["mutated"]:
                    return 3
                target = Path("/work/repo", file)
                try:
                    target.write_text(mutated)
                    with Path("/work/mutmut-output.txt").open("w") as stream:
                        return subprocess.run(
                            ["python", "-B", "/opt/testforge/wrapper.py", *tests],
                            cwd="/work/repo",
                            stdout=stream,
                            stderr=subprocess.STDOUT,
                        ).returncode
                finally:
                    target.write_text(source)

        tests = request["tests"]
        state().duration_by_test.update({test: 0.0 for test in tests})
        runner = ForkRunner(max_workers=1, test_runner=WrapperRunner())
        runner.startup()
        try:
            runner.submit(key, tests, cpu_time_limit=math.ceil(timeout + 60), estimated_time=0)
            result = runner.wait_for_result()
            data.exit_code_by_key[key] = result.exit_code
            data.durations_by_key[key] = result.duration
            data.save()
            Path("/work/mutmut-result.json").write_text(
                json.dumps(
                    dict(
                        native_id=key,
                        exit_code=data.exit_code_by_key[key],
                        duration_s=result.duration,
                        native_diff=get_diff_for_mutant(key, path=file),
                    )
                )
            )
        finally:
            runner.shutdown()


if __name__ == "__main__":
    main()
