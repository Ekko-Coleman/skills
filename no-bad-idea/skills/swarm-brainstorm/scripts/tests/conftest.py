"""Put the scripts/ directory on sys.path so tests can import stats/filter.

filter.py does a flat ``import stats``, matching how SKILL.md shells out to the
script from inside scripts/. Tests mirror that by importing both modules from
the parent directory.
"""

import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
