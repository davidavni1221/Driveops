import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
# run_eval.py runs inside the simulator container, next to the simulator's generator.
sys.path.insert(0, str(ROOT / "eval"))
sys.path.append(str(ROOT / "simulator"))
