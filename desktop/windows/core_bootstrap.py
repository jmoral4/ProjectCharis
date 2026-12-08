"""Start only the Core package shipped alongside this Desktop bootstrap."""
import sys

if not (sys.flags.isolated and sys.flags.no_site):
    raise SystemExit("Desktop Core requires isolated Python startup (-I -S).")

import importlib.util
from pathlib import Path
import runpy

# Give only the charis package an app-local search path. Do not put the app
# directory on sys.path, where unrelated files could shadow standard modules.
root = Path(__file__).resolve().with_name("charis")
spec = importlib.util.spec_from_file_location("charis", root / "__init__.py",
                                              submodule_search_locations=[str(root)])
package = importlib.util.module_from_spec(spec)
sys.modules["charis"] = package
spec.loader.exec_module(package)
runpy.run_module("charis.windows_desktop", run_name="__main__", alter_sys=True)
