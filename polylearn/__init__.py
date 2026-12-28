"""Polytopia self-play learner: model, arena, PPO trainer and the perpetual loop."""
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))       # makes the sibling ``polysharp`` transport importable
