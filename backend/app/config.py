# AJ74: This file holds every setting (folders, size limits, scales) in ONE place so nothing is hard-coded elsewhere.
from pathlib import Path  # AJ75: pathlib gives safe, Windows-friendly file paths without string gluing.

# AJ76: ROOT is the V1 folder. This file is V1/backend/app/config.py, so three parents up is V1.
ROOT = Path(__file__).resolve().parents[2]
STORAGE = ROOT / "storage"
UPLOADS = STORAGE / "uploads"      # AJ77: uploaded PDFs are copied here, one sub-folder per job, and never modified.
GENERATED = STORAGE / "generated"  # AJ78: crops, annotated PDF copies and reports are written here.
DB_PATH = STORAGE / "db" / "app.db"  # AJ79: the SQLite file that remembers jobs and review requests.
FRONTEND = ROOT / "frontend"

MAX_UPLOAD_MB = 1000  # AJ80: combined drawing sets can be big (raised from 150 on 3 Dec 2026), but an unlimited upload would let one request exhaust the disk.
MAX_PAGES = 500       # AJ81: bounds processing time for a single job (Markup Comparison; raised from 60 on 3 Dec 2026, a 500-page pair was timed).

VIEW_SCALE = 1.0      # AJ82: viewer images are rendered at 1 pixel per PDF point so overlay boxes use plain PDF coordinates.
COMPARE_SCALE = 1.0   # AJ83: comparison images use the same scale; thin CAD lines would vanish at lower resolution.
ALIGN_SCALE = 0.5     # AJ84: global alignment runs on a half-size copy purely for speed.

for _p in (UPLOADS, GENERATED, DB_PATH.parent):  # AJ85: make sure the storage folders exist before anything writes to them.
    _p.mkdir(parents=True, exist_ok=True)
