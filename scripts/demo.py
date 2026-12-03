"""
Demo runner — Deliverable D3.

Runs the full demo in the order the spec asks for:
  1. Inject the failures for every scenario.
  2. Dry run of all scenarios (nothing changes).
  3. Run with execution enabled, including the declined rollback.
  4. Audit report for each scenario of the execution run (D5 evidence).

Usage (from the project root):
    python scripts/demo.py            # run straight through
    python scripts/demo.py --pause    # wait for Enter between steps, for a live demo
    python scripts/demo.py --model anthropic   # use the real model instead of the stub
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCENARIOS = ["flaky_test", "code_defect", "bad_deployment", "human_declines", "repeat_run"]


def _env() -> dict[str, str]:
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([str(ROOT / "src"), str(ROOT / "scripts"), env.get("PYTHONPATH", "")])
    env.setdefault("PYTHONIOENCODING", "utf-8")
    return env


def _run(args: list[str]) -> None:
    print(f"\n$ python {' '.join(args)}\n", flush=True)
    result = subprocess.run([sys.executable, "-W", "ignore", *args], cwd=ROOT, env=_env())
    if result.returncode != 0:
        sys.exit(f"Step failed with exit code {result.returncode}: {' '.join(args)}")


def _step(title: str, pause: bool) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78, flush=True)
    if pause:
        input("Press Enter to continue...")


def _latest_run(mode: str) -> Path:
    runs = sorted((ROOT / "evidence").glob(f"run_*_{mode}"))
    if not runs:
        sys.exit(f"No evidence folder found for mode '{mode}'")
    return runs[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the full capstone demo")
    parser.add_argument("--pause", action="store_true", help="Wait for Enter between steps")
    parser.add_argument("--model", default="stub", choices=["stub", "anthropic", "openai", "azure"])
    args = parser.parse_args()

    _step("Step 1 of 4: inject a failure for every scenario", args.pause)
    _run(["scripts/inject_scenarios.py", "--scenario", "clear"])
    _run(["scripts/inject_scenarios.py", "--scenario", "all"])

    _step("Step 2 of 4: dry run of all scenarios (no changes, no issues, no memory)", args.pause)
    _run(["scripts/run_scenarios.py", "--model", args.model])

    _step("Step 3 of 4: execution enabled, including the declined rollback", args.pause)
    _run(["scripts/run_scenarios.py", "--model", args.model, "--execute"])

    _step("Step 4 of 4: audit evidence for the execution run", args.pause)
    run_dir = _latest_run("execute")
    for name in SCENARIOS:
        audit_dir = run_dir / name / "audit"
        if audit_dir.exists():
            print(f"\n--- {name} ---", flush=True)
            _run(["-m", "cicd_agent", "audit-report", "--audit-dir", str(audit_dir)])

    print(f"\nDemo complete. Evidence: {run_dir.relative_to(ROOT)}")
    print("Per-scenario timelines: <scenario>/audit_report.md. Overall: summary.md")


if __name__ == "__main__":
    main()
