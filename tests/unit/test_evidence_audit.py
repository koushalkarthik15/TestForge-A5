"""Credential scans must catch values crossing streaming chunk boundaries."""

import hashlib

from scripts.audit_day4_evidence import inspect_file


def test_streaming_hash_and_credential_match_across_boundary(tmp_path) -> None:
    path = tmp_path / "evidence.bin"
    content = b"a" * 262140 + b"synthetic-credential" + b"b" * 30
    path.write_bytes(content)
    checksum, matched = inspect_file(path, [b"synthetic-credential"])
    assert matched and checksum == hashlib.sha256(content).hexdigest()
    assert inspect_file(path, [b"absent-value"])[1] is False
    assert inspect_file(path, [])[1] is False
