"""Module OCR Runtime & Worker Process cho dự án Goplay Tool."""

from __future__ import annotations

from goplay_tool.services.ocr.ocr_protocol import OCRResult, OCRWordBox
from goplay_tool.services.ocr.ocr_worker import (
    OCRWorkerClient,
    preprocess_for_ocr,
    run_ocr_worker_stdio,
    run_tesseract_on_image,
)
from goplay_tool.services.ocr.tesseract_manager import TesseractManager, TesseractRuntimeError

__all__ = [
    "OCRResult",
    "OCRWordBox",
    "OCRWorkerClient",
    "TesseractManager",
    "TesseractRuntimeError",
    "preprocess_for_ocr",
    "run_ocr_worker_stdio",
    "run_tesseract_on_image",
]
