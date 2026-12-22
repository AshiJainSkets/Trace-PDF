# AJ320: pytest configuration: puts the backend folder on the import path so tests can "import app...".
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
