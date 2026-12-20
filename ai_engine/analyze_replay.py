import argparse
import json
import sys
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


def main():
    parser = argparse.ArgumentParser(
        description="Analyze a CloudTimeMachine replay report with local Ollama."
    )
    parser.add_argument("report", type=Path, help="Path to a replay JSON report")
    parser.add_argument("--model", default="llama3.2:3b")
    parser.add_argument(
        "--ollama-url",
        default="http://127.0.0.1:11434/api/generate",
    )
    parser.add_argument("--timeout-seconds", type=int, default=120)
    args = parser.parse_args()

    if not args.report.is_file():
        raise SystemExit(f"Replay report not found: {args.report}")

    try:
        report = json.loads(args.report.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise SystemExit(f"Could not read replay report: {exc}")

    required = {
        "replay_id",
        "scenario",
        "target_service",
        "outcome",
        "recovery_duration_ms",
        "database_healthy_after",
    }
    missing = sorted(required - report.keys())
    if missing:
        raise SystemExit(f"Replay report is missing required fields: {', '.join(missing)}")

    evidence = json.dumps(report, indent=2, ensure_ascii=False)
    prompt = f"""You analyze CloudTimeMachine infrastructure replay evidence.

Use only the supplied JSON. Do not invent causes or measurements.
Your answer must explicitly include:
1. The outcome and recovery duration.
2. The requested pause duration. Do not describe it as the measured elapsed time.
3. The exact database_healthy_after value.
4. The total number of health transition events, listing every event ID and
   event type, including repeated event types.
5. What this single replay does and does not establish.

Keep observed facts separate from interpretation. If the cause is unknown,
say so. Keep the answer concise.

Replay report:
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

    print(f"Replay: {report['replay_id']}")
    print(f"Model: {args.model}")
    print()
    print(analysis)


if __name__ == "__main__":
    main()

