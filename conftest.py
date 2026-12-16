"""These extensions run inside Fluxa Code: its backend's modules by their short names (as its
desktop.py imports them), and these extensions as its built-in ones (CE_BUILTIN_PLUGINS_DIR) —
never the user's own folder of extensions.

Fluxa Code is its repository, fluxa-code, beside this one — or wherever FLUXA_CODE says.
"""

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent
CORE = Path(os.environ.get("FLUXA_CODE") or ROOT.parent / "fluxa-code").resolve()
if not (CORE / "backend" / "main.py").is_file():
    raise RuntimeError(f"Fluxa Code is not at {CORE}: put its repository (fluxa-code) beside this "
                       "one, or say where it is in FLUXA_CODE")
sys.path.insert(0, str(CORE / "backend"))
os.environ["CE_BUILTIN_PLUGINS_DIR"] = str(ROOT / "plugins")
os.environ["CE_PLUGINS_DIR"] = str(Path(tempfile.gettempdir()) / "ce-tests-no-user-plugins")

import guard  # noqa: E402 — after the path above

# TestClient's requests say Host: testserver; to the guard, a local name in the tests alone
guard.LOCAL_HOSTS.add("testserver")
