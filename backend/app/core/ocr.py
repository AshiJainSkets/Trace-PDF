# AJ190: This file hides OCR behind a small interface so the engine can be swapped (Tesseract, a cloud OCR, an AI vision model).
import shutil  # AJ191: shutil.which tells us whether the Tesseract program is installed, without crashing if it is not.
from typing import Protocol, Tuple


class OcrEngine(Protocol):
    """AJ192: Any OCR backend only has to provide read(image) -> (text, confidence 0..1)."""
    name: str

    def read(self, image_bgr) -> Tuple[str, float]: ...


class NullOcr:
    """AJ193: Used when no OCR is installed. It returns nothing, so unreadable marks honestly stay BLUE."""
    name = "none"

    def read(self, image_bgr):
        return "", 0.0


class TesseractOcr:
    """AJ194: Optional engine. Confidence is kept so uncertain readings are never presented as certain."""
    name = "tesseract"

    def __init__(self):
        import pytesseract  # AJ195: imported lazily because it is an optional dependency.
        self.pt = pytesseract

    def read(self, image_bgr):
        data = self.pt.image_to_data(image_bgr, output_type=self.pt.Output.DICT)
        words = [(w, float(c)) for w, c in zip(data["text"], data["conf"]) if w.strip() and float(c) >= 0]
        if not words:
            return "", 0.0
        return " ".join(w for w, _ in words), sum(c for _, c in words) / len(words) / 100.0


def get_engine() -> OcrEngine:
    # AJ196: Picks Tesseract when both the Python wrapper and the program exist; otherwise falls back to NullOcr.
    if shutil.which("tesseract"):
        try:
            return TesseractOcr()
        except Exception:
            pass
    return NullOcr()
