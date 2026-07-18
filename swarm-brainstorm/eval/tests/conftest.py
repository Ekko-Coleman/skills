"""Put the eval/ directory on sys.path so tests can flat-import
run_eval/judge/datasets, mirroring scripts/tests/conftest.py's convention
for scripts/filter.py.
"""

import sys
from pathlib import Path

EVAL_DIR = Path(__file__).resolve().parent.parent
if str(EVAL_DIR) not in sys.path:
    sys.path.insert(0, str(EVAL_DIR))
