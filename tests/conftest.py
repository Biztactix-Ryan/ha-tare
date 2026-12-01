"""Make the integration's Home-Assistant-free modules importable without Home Assistant installed: register
the package by path so its __init__.py (which needs Home Assistant) is not executed."""

import sys
import types
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parents[1] / "custom_components" / "tare"

if "tare" not in sys.modules:
    package = types.ModuleType("tare")
    package.__path__ = [str(PACKAGE_DIR)]
    sys.modules["tare"] = package
