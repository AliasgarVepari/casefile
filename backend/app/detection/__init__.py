"""Deterministic rules R1 to R5 and the flags they raise.

Must never import from `app.simulator`: detection works from events alone.
`tests/test_isolation.py` enforces this.
"""

from app.detection.config import DetectionConfig
from app.detection.detector import Detector

__all__ = ["DetectionConfig", "Detector"]
