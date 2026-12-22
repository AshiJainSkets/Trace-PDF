# AJ237: This file validates uploaded PDFs (type, size, structure) and stores them safely under V1/storage/uploads.
import uuid  # AJ238: random job ids stop users guessing other jobs and avoid file-name clashes.
import pymupdf as fitz  # AJ239: PyMuPDF opens the PDF; if it cannot parse it, the upload is rejected instead of crashing later.
from . import isolated
from ..config import UPLOADS, MAX_UPLOAD_MB, MAX_PAGES


class UploadError(ValueError):
    """AJ240: Raised with a human-readable message that the API turns into an HTTP 400 response."""


def _probe(data):
    # AJ241: Opens the bytes with PyMuPDF (in the isolated worker, see core/isolated.py) and returns (pages, needs_password).
    doc = fitz.open(stream=data, filetype="pdf")
    try:
        return doc.page_count, bool(doc.needs_pass or doc.is_encrypted)
    finally:
        doc.close()


def validate_pdf_bytes(data: bytes, label: str, *, max_pages=MAX_PAGES):
    # AJ242: Checks size, the %PDF header, encryption and page count. Returns the page count.
    if not data:
        raise UploadError(f"{label}: the file is empty.")
    if len(data) > MAX_UPLOAD_MB * 1024 * 1024:
        raise UploadError(f"{label}: file is larger than the {MAX_UPLOAD_MB} MB limit.")
    if not data[:1024].lstrip().startswith(b"%PDF-"):
        raise UploadError(f"{label}: this is not a PDF file (missing %PDF header).")
    try:
        pages, locked = isolated.invoke("app.core.uploads:_probe", data)
    except Exception as exc:  # AJ243: any parser failure means a corrupt or hostile file; report it plainly.
        raise UploadError(f"{label}: the PDF could not be opened ({exc}).")
    if locked:
        raise UploadError(f"{label}: the PDF is password protected; please upload an unlocked copy.")
    if pages < 1:
        raise UploadError(f"{label}: the PDF has no pages.")
    if pages > max_pages:
        raise UploadError(f"{label}: has {pages} pages; the limit is {max_pages}.")
    return pages


def store_upload(marked_bytes, updated_bytes, *, labels=("Marked PDF", "Updated PDF"), max_pages=MAX_PAGES):
    # AJ244: Validates both files, then writes them to uploads/<job_id>/. Returns (job_id, marked_path, updated_path).
    validate_pdf_bytes(marked_bytes, labels[0], max_pages=max_pages)
    validate_pdf_bytes(updated_bytes, labels[1], max_pages=max_pages)
    job_id = uuid.uuid4().hex[:12]
    folder = UPLOADS / job_id
    folder.mkdir(parents=True)
    mp, up = folder / "marked.pdf", folder / "updated.pdf"  # AJ245: fixed internal names avoid path-traversal tricks; the display names are kept in the job record.
    mp.write_bytes(marked_bytes)
    up.write_bytes(updated_bytes)
    return job_id, mp, up
