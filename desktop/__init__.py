"""Skets Trace PDF native desktop application (PySide6 / Qt).

The PDF, comparison, overlay and takeoff engine lives in backend/app and is called in-process; there is no web server.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "backend") not in sys.path:
    sys.path.insert(0, str(ROOT / "backend"))

# Collaborative Review is hidden for now: the Collaborate ribbon group (packages, XFDF, sync folder, live sync), the Replies
# box on markups, its Home card and its guide page. Set to True to bring all of it back; the code behind it is unchanged.
COLLABORATION = False

# Batch Link is hidden for now (user, 9 December 2026): its button in the Sheets group, its line on the Home card and its guide
# page. Links already in a drawing still work and still export. Set to True to bring it back; the code behind it is unchanged.
BATCH_LINK = False
