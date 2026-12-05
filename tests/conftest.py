"""Make the engine importable without Home Assistant installed.

The integration package's __init__ imports Home Assistant, so the tests load
engine.py directly from its folder instead of through the package.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "custom_components" / "smart_climate"))
