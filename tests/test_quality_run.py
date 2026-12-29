"""Verify offline preparation before any service or container starts."""

import os
import sys
from contextlib import nullcontext
from types import SimpleNamespace

import pytest

from scripts import quality_run as runner


@pytest.mark.parametrize("context", [True, False])
def test_refuse_remote_docker(monkeypatch, context):
    if context:
        monkeypatch.setenv("DOCKER_CONTEXT", "remote")
        monkeypatch.setenv("DOCKER_HOST", "unix:///var/run/docker.sock")
        monkeypatch.setattr(runner, "docker", lambda *_: "ssh://remote.invalid")
    else:
        monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
        monkeypatch.setenv("DOCKER_HOST", "tcp://remote.invalid")
    monkeypatch.setattr(runner, "container", lambda *_: pytest.fail("Unexpected Docker run"))
    with pytest.raises(RuntimeError, match="local Docker"), runner.database():
        pytest.fail("Unexpected database")


@pytest.mark.parametrize("existing", [True, False])
def test_baseline_needs_approved_answers_and_no_existing_file(tmp_path, monkeypatch, existing):
    monkeypatch.setattr(sys, "argv", ["quality_run", "--baseline"])
    monkeypatch.setattr(runner, "HERE", tmp_path)
    monkeypatch.setattr(runner, "database", lambda: pytest.fail("Unexpected database"))
    (tmp_path / "reviews.json").write_text("{}")
    baseline = tmp_path / "baseline.json"
    if existing:
        baseline.write_text("{}")
    with pytest.raises(SystemExit) as err:
        runner.main()
    assert err.value.code == 2
    assert baseline.exists() == existing


def test_prepare_runs_only_local_commands_and_restores_environment(monkeypatch):
    monkeypatch.setattr(sys, "argv", ["quality_run"])
    for name in (
        "SOURCEBOUND_API_DATABASE_URL",
        "SOURCEBOUND_TEST_DATABASE_URL",
        "GEMINI_API_KEY",
        "SOURCEBOUND_API_GEMINI_KEY",
        "LANGSMITH_TRACING",
    ):
        monkeypatch.setenv(name, "inherited")
    before = os.environ.copy()
    calls = []

    def simulate(cmd, **kwargs):
        assert "inherited" not in kwargs.get("env", os.environ).values()
        if cmd[2] == "evals":
            assert kwargs["env"]["SOURCEBOUND_TEST_DATABASE_URL"] == "local-owner"
        calls.append(cmd[2:])

    async def fake(args):
        assert not args.live and not args.resume
        assert os.environ["SOURCEBOUND_API_DATABASE_URL"] == "local-reader"
        assert not os.getenv("GEMINI_API_KEY")
        if args.command == "development":
            assert args.pilot == "pilot"
        calls.append([args.command])
        return SimpleNamespace(
            run=SimpleNamespace(id=args.command, config=SimpleNamespace(live=False)),
            projection=SimpleNamespace(calls=0),
        )

    monkeypatch.setattr(runner, "database", lambda: nullcontext(("local-owner", "local-reader")))
    monkeypatch.setattr(runner.subprocess, "run", simulate)
    monkeypatch.setattr(runner, "experiment", fake)
    runner.main()
    assert os.environ.copy() == before
    assert calls == [
        ["evals", "run"],
        ["pilot"],
        ["development"],
        ["evals.review"],
        ["evals.quality", "development"],
    ]
