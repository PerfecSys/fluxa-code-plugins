"""The extensions in a real browser: Fluxa Code's own fixtures (its tests/e2e/conftest.py — a
server of its own per module, a throwaway config and workspace, the shared browser), with these
extensions loaded (the root conftest.py says where they are).

    uv run python -m pytest tests/e2e          # needs: uv run python -m playwright install chromium
"""

import importlib.util
import os
import sys
from pathlib import Path

CORE = Path(os.environ.get("FLUXA_CODE") or Path(__file__).resolve().parents[3] / "fluxa-code").resolve()
_spec = importlib.util.spec_from_file_location("fluxa_code_e2e", CORE / "tests" / "e2e" / "conftest.py")
_core = importlib.util.module_from_spec(_spec)
sys.modules["fluxa_code_e2e"] = _core
_spec.loader.exec_module(_core)

# the fixtures (browser, server, page) and the helpers the tests import (api, reload, wait_for…)
globals().update({name: value for name, value in vars(_core).items() if not name.startswith("_")})
