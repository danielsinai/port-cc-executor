import sys
from pathlib import Path

# integration.py and main.py live at the repo root, like every Ocean integration.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
