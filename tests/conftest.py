"""Make the repository importable: custom_components.tuya_local_easyconf and tests.fakedevice."""

from __future__ import annotations

from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
