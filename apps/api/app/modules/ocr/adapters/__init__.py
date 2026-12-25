"""The recognizers: Mistral OCR, and a mock that reads nothing."""

from app.modules.ocr.adapters.mistral import MistralRecognizer
from app.modules.ocr.adapters.mock import MockRecognizer

__all__ = ["MistralRecognizer", "MockRecognizer"]
