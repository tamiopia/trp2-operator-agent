"""Run the eval cases k times each against this agent, through the local test bed, and record pass^k.

The cases and the grader live in sim-hours-local (operator mode), outside this repo, so the agent
can't see the checks (held-out, as TRP asks). This script starts the test bed, which starts this
agent as a child process for every run (and restarts it when a crash fault kills it).

  python evals/run_evals.py --sim ../sim-hours-local --runs 3                 # all 15 cases, on Groq (GROQ_API_KEY in .env)
  python evals/run_evals.py --sim ../sim-hours-local --case f1-stale-price --runs 5

Every run calls Groq. `--fake-brain` is for the sandbox only (no key): it starts the agent through
tests/fake_brain_agent.py, a test double, and the result file says so.

Writes evals/results/<agent version>-<groq|fake-brain>-<date>.json and prints the table.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from operator_agent import __version__  # noqa: E402
from operator_agent import config  # noqa: E402,F401  loads .env so --mode auto passes GROQ_API_KEY on to the agent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sim", default=os.environ.get("SIM_HOURS_DIR", str(ROOT.parent / "sim-hours-local")))
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--case", default=None)
    ap.add_argument("--fake-brain", action="store_true", help="sandbox only: the test double in place of Groq")
    ap.add_argument("--port", default="7411")
    a = ap.parse_args()
    sim = Path(a.sim).resolve()
    if not (sim / "operator.mjs").exists():
        print(f"no operator.mjs in {sim}: pass --sim <path to sim-hours-local> (branch with operator mode)")
        return 2
    node = shutil.which("node")
    if not node:
        print("node is not installed (needs Node 18+)")
        return 2
    mode = "fake-brain" if a.fake_brain else "groq"
    if not a.fake_brain and not os.environ.get("GROQ_API_KEY"):
        print("GROQ_API_KEY is not set (put it in .env): every agent decision comes from Groq")
        return 2
    agent = (f'"{sys.executable}" "{ROOT / "tests" / "fake_brain_agent.py"}"' if a.fake_brain
             else f'"{sys.executable}" -m operator_agent run')
    cmd = [node, "operator.mjs", "run", "--runs", str(a.runs), "--agent", agent, "--agent-dir", str(ROOT),
           "--model-mode", mode, "--port", a.port]
    cmd += ["--case", a.case] if a.case else ["--all"]
    print("running:", " ".join(cmd), flush=True)
    rc = subprocess.call(cmd, cwd=sim)
    res = json.loads((sim / "runs" / "operator-results.json").read_text())
    rows = [r for r in res["runs"] if (not a.case or r["case"] == a.case)]
    out = ROOT / "evals" / "results" / f"{__version__}-{mode}-{dt.date.today().isoformat()}.json"
    out.write_text(json.dumps({"agent_version": __version__, "model_mode": mode, "k": a.runs,
                               "ran_at": dt.datetime.now().isoformat(timespec="seconds"), "cases": rows}, indent=1))
    print(f"\nwrote {out.relative_to(ROOT)}")
    return rc


if __name__ == "__main__":
    sys.exit(main())
