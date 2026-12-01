"""Tools/OCR — standalone, fully local OCR tool.

Independent of NLUI: this package never imports from the app, never makes
network calls, and never downloads. The app reaches it only through the
backend adapter (NLUI/ocr_adapter.py) and the /api/tools/ocr endpoints.
"""

from .ocr import OcrOptions, OcrResult, detect_engine, extract  # noqa: F401

__all__ = ["OcrOptions", "OcrResult", "detect_engine", "extract"]
