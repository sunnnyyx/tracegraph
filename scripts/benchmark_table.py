"""Generate or verify the README benchmark block from the recorded JSON report."""
import argparse
import json
from math import sqrt
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
START = "<!-- benchmark:start -->"
END = "<!-- benchmark:end -->"


def interval(successes: int, total: int) -> str:
    z = 1.95996398454
    proportion = successes / total
    denominator = 1 + z * z / total
    center = (proportion + z * z / (2 * total)) / denominator
    radius = z * sqrt((proportion * (1 - proportion) + z * z / (4 * total)) / total) / denominator
    return f"{max(0, center - radius):.0%}–{min(1, center + radius):.0%}"


def render(report: dict[str, Any]) -> str:
    rows = [
        "| Mode | Recall@5 | MRR | Multi-hop complete (95% CI) | Abstention accuracy | Conflicts found | Citation precision |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for mode, entry in report["modes"].items():
        cases = entry["cases"]
        multi = [case for case in cases if case["category"] == "multi-hop"]
        conflicts = [case for case in cases if case["expected_outcome"] == "conflict"]
        complete = sum(case["metrics"]["answer_completeness"] == 1 for case in multi)
        abstentions = sum(case["abstained"] == case["expected_abstention"] for case in cases)
        detected = sum(case["outcome"] == "conflict" for case in conflicts)
        metrics = entry["aggregate"]
        rows.append(f"| {mode.capitalize()} | {metrics['recall_at_k']:.2%} | {metrics['reciprocal_rank']:.3f} | "
                    f"{complete}/{len(multi)} ({interval(complete, len(multi))}) | "
                    f"{abstentions}/{len(cases)} | {detected}/{len(conflicts)} | {metrics['citation_precision']:.1%} |")
    return "\n".join(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "benchmark-report.json")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generated = render(json.loads(args.report.read_text()))
    readme = ROOT / "README.md"
    text = readme.read_text()
    first, remainder = text.split(START, 1)
    current, last = remainder.split(END, 1)
    if args.check:
        if current.strip() != generated:
            raise SystemExit("README benchmark table differs from the JSON report.")
    else:
        readme.write_text(f"{first}{START}\n{generated}\n{END}{last}")


if __name__ == "__main__":
    main()
