"""Measure summary-prompt temporal/attribution correctness (NEU-453) against the labeled
fixture. Generates each blurb with the real summary model, then grades it with an LLM judge.
No DB. Run in the container with a real key in .env:

    task shell
    python scripts/validate_summaries.py [tests/fixtures/synthesize/summary_cases.json]
    python scripts/validate_summaries.py --provider deepinfra \\
        --model deepseek-ai/DeepSeek-V4-Flash --judge-provider anthropic \\
        --judge-model claude-opus-5-5 --repeats 3 --raw summarize.jsonl.gz

Prints per-case PASS/FAIL + the judge's reason, an aggregate, the run's call summary and the
judge's cost. Costs one summary call and one judge call per case.

**An arm** (NEU-3012). `--provider` and `--model` together run the stage on that pair through
the gateway; with neither, the configured pair, which must be Anthropic
(`upmovies.llm.offline`). The judge is `--judge-provider` and `--judge-model`, or the configured
cluster pair without them, and it stays fixed across arms. Its calls are kept apart from the
arm's: they are not in the call summary, and their cost is its own line. A summary call that
fails or does not parse fails its case. A judge reply that does not parse is asked again, up
to three more times, and then the script exits: that run is repeated, not scored."""

import argparse
import asyncio

from upmovies.config import get_settings
from upmovies.llm import CallLog, Completer, Gateway
from upmovies.llm.offline import (
    CallRecorder,
    add_arm_arguments,
    resolve_arm,
    summarize_calls,
)
from upmovies.synthesize.summarizer import summarize_event
from upmovies.synthesize.summary_eval import (
    JudgeVerdict,
    SummaryCase,
    build_judge_request,
    event_for_case,
    load_summary_cases,
    try_parse_judge_verdict,
)

DEFAULT_FIXTURE = "tests/fixtures/synthesize/summary_cases.json"
# The first ask and up to three more (D-3012.4).
JUDGE_ATTEMPTS = 4


async def judge_blurb(
    *, judge: Completer, model: str, case: SummaryCase, blurb: str, calls: CallLog
) -> JudgeVerdict:
    """The judge's verdict on one blurb, asked up to `JUDGE_ATTEMPTS` times for a reply that
    parses. Exits when none does: a judge that cannot answer is no verdict on the blurb."""
    for _ in range(JUDGE_ATTEMPTS):
        result = await judge.complete_call(
            model=model, prompt=build_judge_request(case, blurb), calls=calls
        )
        verdict = try_parse_judge_verdict(result.text)
        calls.set_parse_ok(verdict is not None)
        if verdict is not None:
            return verdict
    raise SystemExit(
        f"the judge gave no verdict that parses for case {case.name!r} in {JUDGE_ATTEMPTS} "
        "attempts: repeat this run"
    )


async def summary_run(
    *,
    client: Completer,
    model: str,
    prompt_version: str,
    judge: Completer,
    judge_model: str,
    cases: list[SummaryCase],
    judge_calls: CallLog,
    recorder: CallRecorder | None = None,
    run: int = 1,
) -> int:
    """Summarize and judge every case once. Returns how many passed."""
    passed = 0
    for case in cases:
        calls = CallLog()
        try:
            summary = await summarize_event(
                client=client,
                model=model,
                prompt_version=prompt_version,
                event=event_for_case(case),
                run_date=case.as_of_date,
                calls=calls,
            )
        except Exception as exc:  # noqa: BLE001 - report, do not crash the whole run
            print(f"FAIL  {case.name}: no summary ({exc!r})")
            continue
        finally:
            if recorder is not None:
                recorder.add(run, [case.name], calls.results)

        verdict = await judge_blurb(
            judge=judge, model=judge_model, case=case, blurb=summary.summary, calls=judge_calls
        )
        passed += verdict.passed
        print(f"{'PASS' if verdict.passed else 'FAIL'}  {case.name}")
        print(f"      blurb:  {summary.summary}")
        print(f"      reason: {verdict.reason}")
    return passed


async def main(args: argparse.Namespace) -> None:
    settings = get_settings()
    arm = resolve_arm(settings, "summarize", args.provider, args.model)
    judge_arm = resolve_arm(settings, "cluster", args.judge_provider, args.judge_model)
    print(arm.label())
    print(f"judge: {judge_arm.label()}")
    cases = load_summary_cases(args.fixture)

    recorder = CallRecorder(arm)
    overrides = {"summarize": arm.provider, "cluster": judge_arm.provider}
    async with Gateway(settings, overrides=overrides) as gw:
        client, judge = gw.for_stage("summarize"), gw.for_stage("cluster")
        for run in range(1, args.repeats + 1):
            print(f"\n=== run {run} ===")
            judge_calls = CallLog()
            passed = await summary_run(
                client=client,
                model=arm.model,
                prompt_version=settings.summary_prompt_version,
                judge=judge,
                judge_model=judge_arm.model,
                cases=cases,
                judge_calls=judge_calls,
                recorder=recorder,
                run=run,
            )
            judged = summarize_calls(judge_calls.results, judge_arm.rates)
            print(f"\n=== SUMMARY EVAL ===  {passed}/{len(cases)} passed")
            print(f"\n=== CALLS ===\n{recorder.summary(run).format()}")
            print(f"judge: calls={judged.calls} cost=${judged.cost_usd:.4f}")
    if args.raw:
        recorder.write_raw(args.raw)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("fixture", nargs="?", default=DEFAULT_FIXTURE)
    add_arm_arguments(parser)
    parser.add_argument("--judge-provider", help="the judge's provider (with --judge-model)")
    parser.add_argument("--judge-model", help="the judge's model (with --judge-provider)")
    return parser.parse_args()


if __name__ == "__main__":
    asyncio.run(main(_parse_args()))
