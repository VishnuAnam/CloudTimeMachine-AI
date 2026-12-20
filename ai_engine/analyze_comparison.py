import argparse
import json
import math
import statistics
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def build_summary(comparison):
    strategies = comparison.get("strategies")
    if not isinstance(strategies, list) or len(strategies) < 2:
        raise SystemExit("Comparison JSON must contain at least two strategies.")

    summaries = []
    for strategy in strategies:
        name = strategy.get("name")
        samples = strategy.get("samples")
        if not name or not isinstance(samples, list) or not samples:
            raise SystemExit("Each strategy needs a name and at least one sample.")

        durations = []
        for sample in samples:
            duration = sample.get("recovery_duration_ms")
            if type(duration) not in (int, float) or not math.isfinite(duration):
                raise SystemExit(f"Invalid recovery duration in strategy: {name}")
            durations.append(float(duration))

        summaries.append({
            "name": name,
            "sample_count": len(samples),
            "api_recovered_count": sum(
                sample.get("api_recovered") is True for sample in samples
            ),
            "median_recovery_ms": round(statistics.median(durations), 2),
            "minimum_recovery_ms": round(min(durations), 2),
            "maximum_recovery_ms": round(max(durations), 2),
            "samples": samples,
            "database_notes": {
                key: value
                for key, value in strategy.items()
                if key.startswith("database_")
            },
        })

    fastest = min(summaries, key=lambda item: item["median_recovery_ms"])
    slowest = max(summaries, key=lambda item: item["median_recovery_ms"])
    difference_ms = round(
        slowest["median_recovery_ms"] - fastest["median_recovery_ms"], 2
    )
    difference_percent = (
        round(difference_ms / fastest["median_recovery_ms"] * 100, 2)
        if fastest["median_recovery_ms"] > 0
        else None
    )

    return {
        "comparison_id": comparison.get("comparison_id"),
        "service": comparison.get("service"),
        "planned_outage_seconds": comparison.get("planned_outage_seconds"),
        "measurement_note": comparison.get("measurement_note"),
        "strategies": summaries,
        "median_comparison": {
            "faster_strategy_in_this_sample": fastest["name"],
            "slower_strategy_in_this_sample": slowest["name"],
            "difference_ms": difference_ms,
            "slower_percent_vs_faster": difference_percent,
        },
    }


def main():
    parser = argparse.ArgumentParser(
        description="Compare recovery strategies using local Ollama."
    )
    parser.add_argument("comparison", type=Path, help="Path to comparison JSON")
    parser.add_argument("--model", default="llama3.2:3b")
    parser.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434/api/generate",
    )
    parser.add_argument("--timeout-seconds", type=int, default=120)
    args = parser.parse_args()

    if not args.comparison.is_file():
        raise SystemExit(f"Comparison file not found: {args.comparison}")

    try:
        comparison = json.loads(args.comparison.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read comparison file: {exc}")

    summary = build_summary(comparison)
    evidence = json.dumps(summary, indent=2, ensure_ascii=False)
    prompt = f"""You explain CloudTimeMachine recovery strategy measurements.

Use only the supplied JSON. Do not invent facts or calculate new metrics.
The program-calculated medians and differences are authoritative.

Write plain text under these headings: Results, Interpretation, Limits.
Do not make a Markdown table.

In Results, state the sample count and median for each strategy, then state
the faster strategy in this sample and the supplied difference. Do not add
other comparison metrics.

For database health, describe only the per-sample fields and database_notes
shown in the JSON. Do not infer per-run database checks from a series-level
check, or claim checks that are not present.

In Interpretation, say what the local sample suggests without claiming the
faster strategy will always win. In Limits, mention the three runs per
strategy, one local comparison scenario, and that timings include the planned
outage and local timing overhead. Do not invent causes.

Comparison data:
{evidence}
"""

    payload = json.dumps({
        "model": args.model,
        "prompt": prompt,
        "stream": False,
        "options": {"temperature": 0},
    }).encode("utf-8")

    request = Request(
        args.ollama_url,
        data=payload,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urlopen(request, timeout=args.timeout_seconds) as response:
            result = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise SystemExit(f"Ollama returned HTTP {exc.code}: {details}")
    except URLError as exc:
        raise SystemExit(
            f"Could not reach local Ollama at {args.ollama_url}: {exc.reason}"
        )
    except TimeoutError:
        raise SystemExit("Ollama did not respond before the timeout.")

    analysis = result.get("response", "").strip()
    if not analysis:
        raise SystemExit("Ollama returned an empty analysis.")

    print(f"Comparison: {summary['comparison_id']}")
    print(f"Model: {args.model}")
    print(f"Calculated medians: {json.dumps(summary['median_comparison'])}")
    print()
    print("Database checks from supplied data:")
    for item in summary["strategies"]:
        print(f"- {item['name']}:")
        per_run_db = [
            sample["database_healthy_after"]
            for sample in item["samples"]
            if "database_healthy_after" in sample
        ]
        if per_run_db:
            healthy_count = sum(value is True for value in per_run_db)
            print(f"  database_healthy_after true: {healthy_count}/{len(per_run_db)}")

        for key, value in item["database_notes"].items():
            print(f"  {key}: {value}")

    print()
    print(analysis)


if __name__ == "__main__":
    main()


