"""`scripts/check_stage_routing.py` — one real call per stage proves a container's routing
(NEU-3013, D-3013.4).

These pin what the script reports, against a fake gateway so no call leaves the process:
every stage is called with the model its settings name, one stage's failure neither hides
the others nor lets the script exit 0, and no line it prints carries a key.
"""

import scripts.check_stage_routing as check_stage_routing
from scripts.check_stage_routing import StageCheck, check_stages, format_line
from upmovies.config import Settings
from upmovies.llm.gateway import STAGES
from upmovies.llm.types import CallLog, CallResult, Prompt, Usage

_ANTHROPIC_KEY = "sk-ant-secret-anthropic"
_DEEPINFRA_KEY = "di-secret-deepinfra"

# The NEU-3013 split, so the fake answers for the routing production is moving to.
_ENV = {
    "DATABASE_URL": "postgresql+asyncpg://a:b@c:5432/d",
    "ADMIN_TOKEN": "xxx",
    "TMDB_BASE_URL": "http://tmdb-proxy:8000/3",
    "ANTHROPIC_API_KEY": _ANTHROPIC_KEY,
    "DEEPINFRA_API_KEY": _DEEPINFRA_KEY,
    "LINK_PROVIDER": "deepinfra",
    "LINK_MODEL": "deepseek-ai/DeepSeek-V4-Flash",
    "CLUSTER_PROVIDER": "anthropic",
    "CLUSTER_MODEL": "claude-opus-5-5",
    "SUMMARY_PROVIDER": "anthropic",
    "SUMMARY_MODEL": "claude-haiku-5-5",
    "RESOLVE_PROVIDER": "deepinfra",
    "RESOLVE_MODEL": "deepseek-ai/DeepSeek-V4-Pro",
    "LINK_EFFORT": "",
    "CLUSTER_EFFORT": "",
    "SUMMARY_EFFORT": "",
    "RESOLVE_EFFORT": "",
}

_PROVIDERS = {
    "link": "deepinfra",
    "cluster": "anthropic",
    "summarize": "anthropic",
    "resolve": "deepinfra",
}


def _settings(monkeypatch) -> Settings:
    for key, value in _ENV.items():
        monkeypatch.setenv(key, value)
    return Settings()  # type: ignore[call-arg]


class _FakeCompleter:
    def __init__(self, stage: str, gateway: "_FakeGateway"):
        self._stage = stage
        self._gateway = gateway

    async def complete_call(self, *, model: str, prompt: Prompt, calls: CallLog) -> CallResult:
        self._gateway.called.append((self._stage, model))
        if self._stage in self._gateway.failing:
            # A provider error whose message echoes the key: only the type may be printed.
            raise PermissionError(f"invalid x-api-key {_ANTHROPIC_KEY} / {_DEEPINFRA_KEY}")
        return calls.record(
            CallResult(text="ok", usage=Usage(input_tokens=20, output_tokens=5), latency_ms=300)
        )


class _FakeGateway:
    def __init__(self, failing: frozenset[str] = frozenset()):
        self.failing = failing
        self.called: list[tuple[str, str]] = []

    def provider_for(self, stage: str) -> str:
        return _PROVIDERS[stage]

    def for_stage(self, stage: str) -> _FakeCompleter:
        return _FakeCompleter(stage, self)


async def test_every_stage_is_called_with_its_configured_model(monkeypatch):
    gateway = _FakeGateway()
    checks = [c async for c in check_stages(_settings(monkeypatch), gateway)]

    assert [c.stage for c in checks] == list(STAGES)
    assert gateway.called == [
        ("link", "deepseek-ai/DeepSeek-V4-Flash"),
        ("cluster", "claude-opus-5-5"),
        ("summarize", "claude-haiku-5-5"),
        ("resolve", "deepseek-ai/DeepSeek-V4-Pro"),
    ]
    assert all(c.ok for c in checks)
    assert [c.provider for c in checks] == [_PROVIDERS[s] for s in STAGES]
    assert all(c.effort is None for c in checks)
    assert all(c.cost_usd > 0 for c in checks)


async def test_a_failing_stage_is_reported_and_the_others_still_run(monkeypatch):
    gateway = _FakeGateway(failing=frozenset({"cluster"}))
    checks = [c async for c in check_stages(_settings(monkeypatch), gateway)]

    assert [stage for stage, _ in gateway.called] == list(STAGES)
    by_stage = {c.stage: c for c in checks}
    assert not by_stage["cluster"].ok
    assert by_stage["cluster"].error_type == "PermissionError"
    assert all(by_stage[s].ok for s in STAGES if s != "cluster")


def test_a_line_names_the_pair_and_the_outcome():
    ok = StageCheck("cluster", "anthropic", "claude-opus-5-5", None, ok=True, latency_ms=812)
    failed = StageCheck(
        "summarize", "anthropic", "claude-haiku-5-5", None, ok=False, error_type="AuthError"
    )

    assert "cluster" in format_line(ok)
    assert "anthropic" in format_line(ok)
    assert "claude-opus-5-5" in format_line(ok)
    assert "effort=unset" in format_line(ok)
    assert " ok 812ms" in format_line(ok)
    assert "FAILED AuthError" in format_line(failed)


async def _run_main(monkeypatch, capsys, gateway: _FakeGateway) -> tuple[int, str]:
    settings = _settings(monkeypatch)

    class _GatewayContext:
        def __init__(self, settings: Settings):
            pass

        async def __aenter__(self) -> _FakeGateway:
            return gateway

        async def __aexit__(self, *exc: object) -> None:
            return None

    monkeypatch.setattr(check_stage_routing, "get_settings", lambda: settings)
    monkeypatch.setattr(check_stage_routing, "Gateway", _GatewayContext)
    code = await check_stage_routing.main()
    return code, capsys.readouterr().out


async def test_main_prints_one_line_per_stage_and_exits_0_when_all_are_ok(monkeypatch, capsys):
    code, out = await _run_main(monkeypatch, capsys, _FakeGateway())

    assert code == 0
    lines = out.strip().splitlines()
    assert len(lines) == len(STAGES)
    assert all(" ok " in line for line in lines)


async def test_main_exits_non_zero_when_any_stage_fails(monkeypatch, capsys):
    code, out = await _run_main(monkeypatch, capsys, _FakeGateway(failing=frozenset({"link"})))

    assert code == 1
    assert len(out.strip().splitlines()) == len(STAGES)


async def test_no_line_carries_a_key(monkeypatch, capsys):
    _, out = await _run_main(monkeypatch, capsys, _FakeGateway(failing=frozenset({"resolve"})))

    assert _ANTHROPIC_KEY not in out
    assert _DEEPINFRA_KEY not in out
