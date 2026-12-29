"""Partition completeness, balance, and fail-closed tests for py-test-shard."""

from __future__ import annotations

import pytest

from tau_dev import repo_tasks


def test_parse_shard_valid_and_invalid() -> None:
    assert repo_tasks.parse_shard("1/2") == (1, 2)
    assert repo_tasks.parse_shard("3/3") == (3, 3)
    for bad in ("0/2", "3/2", "1/0", "1", "a/b", "1/2/3", ""):
        with pytest.raises(ValueError, match="invalid shard"):
            repo_tasks.parse_shard(bad)


def test_snake_draft_balances_heavy_test_files() -> None:
    files = [f"tests/t{i}.py" for i in range(6)]
    assert repo_tasks.select_py_test_shard(files, 1, 2) == [
        "tests/t0.py",
        "tests/t3.py",
        "tests/t4.py",
    ]
    assert repo_tasks.select_py_test_shard(files, 2, 2) == [
        "tests/t1.py",
        "tests/t2.py",
        "tests/t5.py",
    ]


def test_real_py_test_files_partition_completely() -> None:
    all_files = repo_tasks.discover_py_test_files()
    assert len(all_files) > 50
    for count in (1, 2, 3, 4):
        shards = [
            repo_tasks.select_py_test_shard(all_files, idx, count) for idx in range(1, count + 1)
        ]
        combined = [f for s in shards for f in s]
        assert len(combined) == len(all_files)
        assert set(combined) == set(all_files)
        assert all(shards)


def test_cli_rejects_invalid_shard_fail_closed() -> None:
    assert repo_tasks.main(["py-test-shard"]) == 2
    assert repo_tasks.main(["py-test-shard", "--shard", "0/2"]) == 2
    assert repo_tasks.main(["py-test-shard", "--shard", "3/2"]) == 2


def test_cli_parses_shard_before_double_dash(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[tuple[str, list[str]]] = []

    def fake_run(shard_spec: str, pytest_args: list[str]) -> int:
        seen.append((shard_spec, list(pytest_args)))
        return 0

    monkeypatch.setattr(repo_tasks, "run_py_test_shard", fake_run)
    assert repo_tasks.main(["py-test-shard", "--shard", "1/2", "--", "-n", "auto"]) == 0
    assert seen == [("1/2", ["-n", "auto"])]
