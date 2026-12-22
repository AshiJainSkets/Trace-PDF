# AJ385: Command-line runner: processes a marked/updated PDF pair WITHOUT the web server and writes the three downloads.
# AJ386: Usage:  python tools\run_samples.py "Markup 01.pdf" "Update 01.pdf"   (defaults to both supplied sample pairs)
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))  # AJ387: lets this script import the backend package.
from app import db  # noqa: E402
from app.core import pipeline, uploads  # noqa: E402
from app.outputs.annotated_pdf import build_annotated_pdf  # noqa: E402
from app.outputs.reports import build_xlsx, build_csv, build_pdf  # noqa: E402

SAMPLES = Path(r"D:\Ashi\Projects\Pdf to Pdf Comparision\Sample PDF")


def process(marked: Path, updated: Path):
    # AJ388: Same steps the API performs: validate+store, run the pipeline, then build the annotated PDF, XLSX and CSV ZIP.
    job_id, mp, up = uploads.store_upload(marked.read_bytes(), updated.read_bytes())
    db.save_job(job_id, {"id": job_id, "state": "queued", "marked_path": str(mp), "updated_path": str(up),
                         "marked_name": marked.name, "updated_name": updated.name})
    pipeline.run_job(job_id)
    job, reqs = db.get_job(job_id), db.list_requests(job_id)
    if job["state"] != "done":
        raise SystemExit(f"Job failed: {job.get('error')}")
    outs = [build_annotated_pdf(job, reqs), build_xlsx(job, reqs), build_csv(job, reqs), build_pdf(job, reqs)]
    print(f"\n=== {marked.name} vs {updated.name}  (job {job_id})")
    print("Status counts:", dict(Counter(r.final_status for r in reqs)), "| marks:", len(job["marks"]),
          "accounted:", len({m for r in reqs for m in r.mark_ids}))
    for r in reqs:
        print(f"{r.id} {r.final_status:6} {r.kind:15} {(r.comment_text or '').replace(chr(10), ' ')[:48]!r:52} {(r.evidence or r.reason)[:110]}")
    for o in outs:
        print("Generated:", o)
    return job_id


if __name__ == "__main__":
    if len(sys.argv) == 3:
        process(Path(sys.argv[1]), Path(sys.argv[2]))
    else:
        for n in ("01", "02"):
            process(SAMPLES / f"Markup {n}.pdf", SAMPLES / f"Update {n}.pdf")
