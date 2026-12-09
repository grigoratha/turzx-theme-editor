"""Start Studio using the included relocatable, real Windows CPython.

The full offline distribution bundles the Python 3.12 installation and
third-party packages; no uv venv trampoline or pip setup is necessary.
"""

from pathlib import Path
import runpy
import site
import sys

ROOT = Path(__file__).resolve().parent
SITE = ROOT / "runtime" / "venv" / "Lib" / "site-packages"


def prepare_environment():
    if not SITE.is_dir():
        raise SystemExit("The offline package is incomplete: runtime/venv/Lib/site-packages is missing. Re-extract the full ZIP.")
    site.addsitedir(str(SITE))  # Process installed .pth files as a real venv would.
    site_path = str(SITE)
    if site_path in sys.path:
        sys.path.remove(site_path)
    sys.path.insert(0, site_path)  # Prefer packages from this app's venv.
    sys.path.insert(0, str(ROOT))


def main():
    prepare_environment()
    if len(sys.argv) > 1 and sys.argv[1] == "--check":
        import PIL  # noqa: F401
        import PySide6  # noqa: F401
        import serial  # noqa: F401
        import qtawesome  # noqa: F401
        return
    if len(sys.argv) > 2 and sys.argv[1] == "--module":
        module = sys.argv[2]
        sys.argv = [module] + sys.argv[3:]
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    else:
        sys.argv = [str(ROOT / "studio.py")] + sys.argv[1:]
        runpy.run_path(str(ROOT / "studio.py"), run_name="__main__")


if __name__ == "__main__":
    main()
