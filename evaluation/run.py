"""Run annotated intent/argument regression cases using the active router."""

import argparse
import json
import os
import statistics
import time
from pathlib import Path

from motordesk.agent import choose


def run():
    rows = []
    for case in json.loads(Path(__file__).with_name("cases.json").read_text()):
        state = case.get("state", {"phase": "open"})
        expected = {k: v for k, v in case.items() if k not in ("id", "state", "text")}
        start = time.monotonic()
        try:
            actual = choose(case["text"], state, state.get("slots", [])).model_dump(
                exclude_none=True
            )
        except Exception as e:
            actual = {"error": type(e).__name__}
        rows.append(
            dict(
                id=case["id"],
                passed=actual == expected,
                expected=expected,
                actual=actual,
                ms=round((time.monotonic() - start) * 1000, 2),
            )
        )
    return dict(
        router=os.getenv("LLM_MODEL", "qwen2.5:7b")
        if os.getenv("LLM_BASE_URL")
        else "local rules",
        passed=sum(r["passed"] for r in rows),
        total=len(rows),
        median_ms=statistics.median(r["ms"] for r in rows),
        cases=rows,
    )


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--out", type=Path)
    p.add_argument(
        "--check", action="store_true", help="Exit nonzero on any failed case"
    )
    args = p.parse_args()
    report = run()
    if args.out:
        args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
    print(
        f"{report['router']}: {report['passed']}/{report['total']} exact tool choices and arguments"
    )
    for row in report["cases"]:
        if not row["passed"]:
            print(row["id"], row["actual"])
    if args.check and report["passed"] != report["total"]:
        raise SystemExit(1)
