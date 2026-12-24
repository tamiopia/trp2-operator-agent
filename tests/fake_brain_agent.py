"""TEST ONLY: run the agent with the fake brain in place of Groq, for the sandbox eval runner
(`python evals/run_evals.py --fake-brain`). Never use this for a real run."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import fake_brain  # noqa: E402

fake_brain.install()
from operator_agent.frontdoor.relay_worker import main  # noqa: E402

sys.exit(main())
