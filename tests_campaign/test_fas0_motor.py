"""KLIPP_AI_ENGINE: claude -p med abonnemanget först, API:t vid fel. Underprocessen är alltid mockad."""

from __future__ import annotations

import base64
import json
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from campaign import ai_engine
from campaign.ai_engine import CliFailed, claude_bin, run_claude
from campaign.brain import Brain
from campaign.budget import Budget, BudgetExceeded
from campaign.config import Settings, load_settings
from .conftest import FakeClient

SCHEMA = {"type": "object", "properties": {"tal": {"type": "integer"}}, "required": ["tal"]}
USAGE = {
    "input_tokens": 120,
    "output_tokens": 8,
    "cache_creation_input_tokens": 30,
    "cache_read_input_tokens": 40,
}
PNG = base64.b64encode(b"\x89PNG litet prov").decode("ascii")


class FakeRun:
    """Låtsas-subprocess.run. Sparar argumenten och filerna i mappen medan anropet pågår."""

    def __init__(
        self,
        answer: dict | None = None,
        *,
        returncode: int = 0,
        stdout: str | None = None,
        error: Exception | None = None,
    ):
        self.answer = (
            answer
            if answer is not None
            else {"is_error": False, "result": "", "usage": USAGE, "structured_output": {"tal": 7}}
        )
        self.returncode, self.stdout, self.error = returncode, stdout, error
        self.calls: list[SimpleNamespace] = []

    def __call__(self, args, **kwargs):
        seen = {}
        for flag in ("--add-dir", "--system-prompt-file"):
            if flag in args:
                path = Path(args[args.index(flag) + 1])
                seen[flag] = (
                    sorted(p.name for p in path.iterdir()) if path.is_dir() else path.read_text()
                )
        self.calls.append(SimpleNamespace(args=args, kwargs=kwargs, seen=seen))
        if self.error:
            raise self.error
        out = self.stdout if self.stdout is not None else json.dumps(self.answer)
        return subprocess.CompletedProcess(args, self.returncode, stdout=out, stderr="fel")


@pytest.fixture(autouse=True)
def _closed_breaker(monkeypatch):
    """Varje test börjar med stängd brytare och en egen klocka."""
    monkeypatch.setattr(ai_engine, "_failures", 0)
    monkeypatch.setattr(ai_engine, "_open_until", 0.0)


@pytest.fixture
def fake_run(monkeypatch) -> FakeRun:
    fake = FakeRun()
    monkeypatch.setattr(ai_engine.subprocess, "run", fake)
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    return fake


def _flag(args: list[str], name: str) -> str:
    return args[args.index(name) + 1]


def test_the_command_has_the_flags_and_the_prompt_goes_on_stdin(fake_run) -> None:
    answer = run_claude(
        model="claude-haiku-5-5", system="Du svarar kort.", content="Ge talet 7.", schema=SCHEMA
    )
    assert answer["structured_output"] == {"tal": 7}
    call = fake_run.calls[0]
    args = call.args
    assert args[:2] == ["/fake/bin/claude", "-p"]
    assert _flag(args, "--output-format") == "json"
    assert _flag(args, "--model") == "claude-haiku-5-5"
    assert _flag(args, "--tools") == ""
    assert _flag(args, "--setting-sources") == ""
    assert json.loads(_flag(args, "--json-schema")) == SCHEMA
    for flag in ("--strict-mcp-config", "--disable-slash-commands", "--no-session-persistence"):
        assert flag in args
    assert call.seen["--system-prompt-file"] == "Du svarar kort."
    assert call.kwargs["input"] == "Ge talet 7."
    assert call.kwargs["timeout"] == ai_engine.TIMEOUT_S
    assert "--restricted" in args and _flag(args, "--permission-prompts") == "none"


def test_the_timeout_reaches_subprocess_run(fake_run) -> None:
    run_claude(model="haiku", system="s", content="x", schema=SCHEMA, timeout=12)
    assert fake_run.calls[0].kwargs["timeout"] == 12


def test_a_system_prompt_as_blocks_becomes_text(fake_run) -> None:
    run_claude(
        model="haiku",
        system=[{"type": "text", "text": "Del ett."}, {"type": "text", "text": "Del två."}],
        content="x",
        schema=SCHEMA,
    )
    assert fake_run.calls[0].seen["--system-prompt-file"] == "Del ett.\n\nDel två."


def test_without_schema_there_is_no_json_schema_flag(fake_run) -> None:
    fake_run.answer = {"is_error": False, "result": '{"include": true}', "usage": USAGE}
    assert run_claude(model="haiku", system="s", content="x")["result"] == '{"include": true}'
    assert "--json-schema" not in fake_run.calls[0].args


def test_the_environment_never_has_api_keys(fake_run, monkeypatch) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-hemlig")
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://exempel.invalid")
    monkeypatch.setenv("CLAUDECODE", "1")
    monkeypatch.setenv("CLAUDE_CODE_ENTRYPOINT", "cli")
    monkeypatch.setenv("HOME", "/Users/prov")
    run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
    env = fake_run.calls[0].kwargs["env"]
    assert set(env) <= {"HOME", "USER", "PATH", "LANG", "TMPDIR"}
    assert env["HOME"] == "/Users/prov"
    assert env["PATH"].split(":")[0] == "/fake/bin"


def test_images_become_files_that_read_may_open_and_the_folder_is_removed(fake_run) -> None:
    content = [
        {"type": "text", "text": "Titta på bilden."},
        {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": PNG}},
        {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": PNG}},
    ]
    run_claude(model="haiku", system="s", content=content, schema=SCHEMA)
    call = fake_run.calls[0]
    folder = Path(_flag(call.args, "--add-dir"))
    assert {"bild-1.png", "bild-2.jpg"} <= set(call.seen["--add-dir"])
    assert _flag(call.args, "--tools") == "Read"
    # Read bara i bildmappen, och claude körs i den (--restricted håller filverktygen där)
    assert _flag(call.args, "--allowedTools") == f"Read(/{folder}/**)"
    assert Path(call.kwargs["cwd"]) == folder
    prompt = call.kwargs["input"]
    assert prompt.startswith("Titta på bilden.")
    assert str(folder / "bild-1.png") in prompt and str(folder / "bild-2.jpg") in prompt
    assert not folder.exists()


@pytest.mark.parametrize(
    "fake",
    [
        FakeRun(returncode=1),
        FakeRun(error=subprocess.TimeoutExpired("claude", 300)),
        FakeRun(
            {"is_error": True, "subtype": "error_during_execution", "result": "Usage limit reached"}
        ),
        FakeRun(stdout="inte json"),
        FakeRun({"is_error": False, "result": "text utan schema", "usage": USAGE}),
    ],
)
def test_every_failure_is_cli_failed(fake, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine.subprocess, "run", fake)
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content="x", schema=SCHEMA)


@pytest.mark.parametrize(
    "content",
    [
        [{"type": "text"}],  # KeyError
        [{"type": "image", "source": {"type": "base64", "data": "inte base64!"}}],  # binascii.Error
        [{"type": "image", "source": {"type": "base64"}}],  # KeyError
    ],
)
def test_a_broken_block_is_cli_failed(fake_run, content) -> None:
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content=content, schema=SCHEMA)
    assert fake_run.calls == []


def test_a_broken_system_prompt_is_cli_failed(fake_run) -> None:
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system=[{"type": "text"}], content="x", schema=SCHEMA)


def test_stdout_that_is_not_utf8_is_cli_failed(fake_run) -> None:
    fake_run.error = UnicodeDecodeError("utf-8", b"\xff", 0, 1, "invalid start byte")
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content="x", schema=SCHEMA)


def test_three_failures_in_a_row_skip_claude_for_15_minutes(fake_run, monkeypatch) -> None:
    now = [1000.0]
    monkeypatch.setattr(ai_engine, "_clock", lambda: now[0])
    fake_run.returncode = 1
    for _ in range(3):
        with pytest.raises(CliFailed):
            run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
    assert len(fake_run.calls) == 3
    now[0] += 15 * 60 - 1
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
    assert len(fake_run.calls) == 3  # brytaren är öppen: claude körs inte
    now[0] += 2
    fake_run.returncode = 0
    assert run_claude(model="haiku", system="s", content="x", schema=SCHEMA)["structured_output"]
    assert len(fake_run.calls) == 4 and ai_engine._failures == 0


def test_the_breaker_warns_once_when_it_opens(fake_run, monkeypatch, caplog) -> None:
    monkeypatch.setattr(ai_engine, "_clock", lambda: 1000.0)
    fake_run.returncode = 1
    with caplog.at_level("WARNING", logger="campaign.ai_engine"):
        for _ in range(4):  # det fjärde anropet hoppas över: ingen ny varning
            with pytest.raises(CliFailed):
                run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
    warnings = [r.getMessage() for r in caplog.records if r.levelname == "WARNING"]
    assert warnings == ["claude -p skipped for 15 min after 3 failures in a row"]


def test_a_success_resets_the_count(fake_run, monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "_clock", lambda: 0.0)
    for code in (1, 1, 0, 1, 1):
        fake_run.returncode = code
        try:
            run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
        except CliFailed:
            pass
    fake_run.returncode = 0
    run_claude(model="haiku", system="s", content="x", schema=SCHEMA)
    assert len(fake_run.calls) == 6  # aldrig tre fel i rad: brytaren öppnades inte


def test_an_empty_answer_without_schema_is_cli_failed(fake_run) -> None:
    fake_run.answer = {"is_error": False, "result": "", "usage": USAGE}
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content="x")


def test_without_claude_it_is_cli_failed(monkeypatch) -> None:
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: None)
    with pytest.raises(CliFailed):
        run_claude(model="haiku", system="s", content="x", schema=SCHEMA)


def test_claude_bin_falls_back_to_local_bin(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(ai_engine.shutil, "which", lambda name: None)
    monkeypatch.setattr(ai_engine.Path, "home", lambda: tmp_path)
    assert claude_bin() is None
    local = tmp_path / ".local" / "bin" / "claude"
    local.parent.mkdir(parents=True)
    local.write_text("")
    assert claude_bin() == str(local)


# --- Settings ---


def test_the_engine_is_subscription_by_default(monkeypatch, tmp_path) -> None:
    monkeypatch.delenv("KLIPP_AI_ENGINE", raising=False)
    assert load_settings(tmp_path).ai_engine == "abonnemang"
    monkeypatch.setenv("KLIPP_AI_ENGINE", "api")
    assert load_settings(tmp_path).ai_engine == "api"
    monkeypatch.setenv("KLIPP_AI_ENGINE", "okänd")
    assert load_settings(tmp_path).ai_engine == "abonnemang"


# --- Brain ---


def _rows(budget: Budget) -> list[tuple]:
    with sqlite3.connect(budget.db_path) as con:
        return con.execute(
            "SELECT engine, usd, input_tokens, output_tokens, purpose FROM usage"
        ).fetchall()


def _brain(
    settings: Settings, budget: Budget, engine: str, monkeypatch, api_answer: dict | None = None
):
    settings.ai_engine = engine
    brain = Brain(settings, budget)
    fake = FakeClient(api_answer or {"tal": 9})
    monkeypatch.setattr(brain, "_get_client", lambda: fake)
    return brain, fake


def _ask(brain: Brain) -> dict:
    return brain.ask(
        purpose="rubrik", model="claude-haiku-5-5", system="s", content="x", schema=SCHEMA
    )


def test_brain_with_subscription_uses_claude_and_logs_zero_usd(
    settings, budget, monkeypatch
) -> None:
    brain, fake = _brain(settings, budget, "abonnemang", monkeypatch)
    calls = []
    monkeypatch.setattr(
        ai_engine,
        "run_claude",
        lambda **kw: calls.append(kw) or {"structured_output": {"tal": 7}, "usage": USAGE},
    )
    assert _ask(brain) == {"tal": 7}
    assert calls[0]["schema"] == SCHEMA and calls[0]["model"] == "claude-haiku-5-5"
    assert fake.messages.calls == []
    assert brain.last_usd == 0
    assert _rows(budget) == [("abonnemang", 0, 120, 8, "rubrik")]


def test_the_cap_does_not_stop_the_subscription(settings, monkeypatch, tmp_path) -> None:
    budget = Budget(tmp_path / "b.db", settings.prices_path, 0.0, 0.0)
    brain, _ = _brain(settings, budget, "abonnemang", monkeypatch)
    monkeypatch.setattr(
        ai_engine, "run_claude", lambda **kw: {"structured_output": {"tal": 7}, "usage": USAGE}
    )
    assert _ask(brain) == {"tal": 7}


def test_cli_failed_goes_to_the_api(settings, budget, monkeypatch) -> None:
    brain, fake = _brain(settings, budget, "abonnemang", monkeypatch)

    def fail(**kw):
        raise CliFailed("gränsen nådd")

    monkeypatch.setattr(ai_engine, "run_claude", fail)
    assert _ask(brain) == {"tal": 9}
    assert len(fake.messages.calls) == 1
    assert [row[0] for row in _rows(budget)] == ["api"]
    assert brain.last_usd > 0


def test_budget_exceeded_in_the_fallback_reaches_the_caller(
    settings, monkeypatch, tmp_path
) -> None:
    budget = Budget(tmp_path / "b.db", settings.prices_path, 0.0, 0.0)
    brain, fake = _brain(settings, budget, "abonnemang", monkeypatch)
    tries = []

    def fail(**kw):
        tries.append(1)
        raise CliFailed("fel")

    monkeypatch.setattr(ai_engine, "run_claude", fail)
    with pytest.raises(BudgetExceeded):
        _ask(brain)
    assert fake.messages.calls == [] and tries == [1]


def _no_claude(**kw):
    raise AssertionError("claude -p får inte köras")


def test_engine_api_never_runs_claude(settings, budget, monkeypatch) -> None:
    brain, fake = _brain(settings, budget, "api", monkeypatch)
    monkeypatch.setattr(ai_engine, "run_claude", _no_claude)
    assert _ask(brain) == {"tal": 9}
    assert [row[0] for row in _rows(budget)] == ["api"]


def test_an_injected_client_means_the_api(settings, budget, monkeypatch) -> None:
    settings.ai_engine = "abonnemang"
    monkeypatch.setattr(ai_engine, "run_claude", _no_claude)
    brain = Brain(settings, budget, client=FakeClient({"tal": 3}))
    assert _ask(brain) == {"tal": 3}


def test_brain_is_available_with_the_subscription_and_no_key(settings, budget, monkeypatch) -> None:
    settings.anthropic_api_key = ""
    settings.ai_engine = "abonnemang"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    assert Brain(settings, budget).available
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: None)
    assert not Brain(settings, budget).available
    settings.ai_engine = "api"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    assert not Brain(settings, budget).available


def test_brain_without_a_key_gives_cli_failed_when_claude_fails(
    settings, budget, monkeypatch
) -> None:
    settings.anthropic_api_key = ""
    brain, fake = _brain(settings, budget, "abonnemang", monkeypatch)

    def fail(**kw):
        raise CliFailed("fel")

    monkeypatch.setattr(ai_engine, "run_claude", fail)
    with pytest.raises(CliFailed):
        _ask(brain)
    assert fake.messages.calls == [] and _rows(budget) == []


# --- F3: abonnemanget räcker, nyckeln är reserv ---


def test_claude_ready_with_the_subscription_and_no_key(settings, monkeypatch) -> None:
    settings.anthropic_api_key = ""
    settings.ai_engine = "abonnemang"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    assert settings.claude_ready
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: None)
    assert not settings.claude_ready
    settings.ai_engine = "api"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    assert not settings.claude_ready
    settings.anthropic_api_key = "k"
    assert settings.claude_ready


def test_key_problems_skip_the_claude_key_with_the_subscription(settings, monkeypatch) -> None:
    import shutil

    from campaign import api

    from .conftest import PAKET

    shutil.copy(PAKET / "config.timmy.yaml", settings.root / "config.timmy.yaml")
    settings.anthropic_api_key = ""
    settings.transcribe_engine = "local"
    settings.ai_engine = "abonnemang"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    assert api._describe_profile("skiimasktimmy", settings)["key_problems"] == []
    settings.ai_engine = "api"
    problems = api._describe_profile("skiimasktimmy", settings)["key_problems"]
    assert len(problems) == 1 and "ANTHROPIC_API_KEY" in problems[0]


def test_check_setup_accepts_the_subscription(settings, monkeypatch, capsys) -> None:
    from campaign import cli

    settings.anthropic_api_key = ""
    settings.ai_engine = "abonnemang"
    monkeypatch.setattr(ai_engine, "claude_bin", lambda: "/fake/bin/claude")
    cli.cmd_check_setup(SimpleNamespace(profile="skiimasktimmy"), settings)
    out = capsys.readouterr().out
    assert "OK  Claude via the subscription" in out and "FAIL ANTHROPIC_API_KEY" not in out
    settings.ai_engine = "api"
    cli.cmd_check_setup(SimpleNamespace(profile="skiimasktimmy"), settings)
    assert "FAIL ANTHROPIC_API_KEY in .env" in capsys.readouterr().out
