"""Observe real execution/cache requests without changing backend decisions."""

from testforge.exec.isolated import IsolatedSession
from testforge.exec.sandbox import ExecutionResult
from testforge.mutation.cache import KillMatrix
from testforge.mutation.container import WarmContainer


class ObservedKillMatrix(KillMatrix):
    def __init__(self, delegate: KillMatrix) -> None:
        self.delegate = delegate
        self.connection = delegate.connection
        self.lookup_requests = 0
        self.lookup_hits = 0

    def record(
        self, compatibility: str, mutant_key: str, test_hash: str, node_id: str, *, accepted: bool
    ) -> None:
        self.delegate.record(compatibility, mutant_key, test_hash, node_id, accepted=accepted)

    def lookup(self, compatibility: str, mutant_key: str, selected_hashes: set[str]) -> str | None:
        self.lookup_requests += 1
        result = self.delegate.lookup(compatibility, mutant_key, selected_hashes)
        self.lookup_hits += result is not None
        return result

    def close(self) -> None:
        self.delegate.close()


class ObservedIsolatedSession(IsolatedSession):
    def __init__(self, sandbox: WarmContainer) -> None:
        super().__init__(sandbox)
        self.execution_seconds = 0.0
        self.complete_telemetry = True

    def run(
        self, paths: list[str], timeout_s: float, *, collect_only: bool = False
    ) -> ExecutionResult:
        try:
            result = super().run(paths, timeout_s, collect_only=collect_only)
        except Exception:
            self.complete_telemetry = False
            raise
        self.execution_seconds += result.wall_seconds
        return result
