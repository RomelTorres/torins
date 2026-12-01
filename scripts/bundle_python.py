"""Put a self-contained Python with torins_core installed into apps/desktop/build/python, for the
installers (electron-builder copies it into the app's resources; the app finds it there).

    python3 scripts/bundle_python.py            # needs uv on PATH

The interpreter is a python-build-standalone build (what uv installs), which runs from any folder,
so the installed app needs no Python, uv or compiler on the user's machine.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE = ROOT / "packages" / "core"
OUT = ROOT / "apps" / "desktop" / "build" / "python"
VERSION = "3.12"
WIN = sys.platform == "win32"


def run(*cmd: str | Path, **kw) -> str:
    print("+", " ".join(map(str, cmd)), flush=True)
    return (
        subprocess.run(
            [str(c) for c in cmd],
            check=True,
            text=True,
            capture_output=kw.pop("capture", False),
            **kw,
        ).stdout
        or ""
    )


def main() -> int:
    if shutil.which("uv") is None:
        sys.exit("uv is needed: https://docs.astral.sh/uv/")
    dl = ROOT / "apps" / "desktop" / "build" / "python-dl"
    shutil.rmtree(dl, ignore_errors=True)
    run("uv", "python", "install", VERSION, "--install-dir", dl, "--no-bin")
    src = next(p for p in dl.iterdir() if p.is_dir() and p.name.startswith("cpython-"))
    shutil.rmtree(OUT, ignore_errors=True)
    shutil.copytree(src, OUT, symlinks=True)
    shutil.rmtree(dl, ignore_errors=True)
    py = OUT / ("python.exe" if WIN else "bin/python3")
    # the core and its dependencies from the lock file, not editable, into that interpreter
    req = OUT.parent / "requirements.txt"
    run(
        "uv",
        "export",
        "--project",
        CORE,
        "--frozen",
        "--no-dev",
        "--no-emit-project",
        "--no-hashes",
        "-o",
        req,
    )
    env = {**os.environ, "UV_PYTHON_DOWNLOADS": "never"}
    run(
        "uv",
        "pip",
        "install",
        "--python",
        py,
        "--break-system-packages",
        "--no-cache",
        "-r",
        req,
        env=env,
    )
    run(
        "uv",
        "pip",
        "install",
        "--python",
        py,
        "--break-system-packages",
        "--no-cache",
        "--no-deps",
        CORE,
        env=env,
    )
    req.unlink()
    # trim what an app never needs
    lib = OUT / ("Lib" if WIN else f"lib/python{VERSION}")
    for name in ("test", "idlelib", "tkinter", "turtledemo", "ensurepip", "lib2to3"):
        shutil.rmtree(lib / name, ignore_errors=True)
    for p in list(OUT.rglob("__pycache__")):
        shutil.rmtree(p, ignore_errors=True)
    for p in (OUT / "include", OUT / "share", lib / "site-packages" / "pip"):
        shutil.rmtree(p, ignore_errors=True)
    for p in {
        *OUT.glob("lib/*tcl*"),
        *OUT.glob("lib/*tk*"),
        *OUT.glob("tcl"),
        *lib.glob("site-packages/pip-*"),
    }:
        shutil.rmtree(p, ignore_errors=True) if p.is_dir() else p.unlink()
    print(
        run(
            py,
            "-c",
            "import torins_core, manifold3d, cv2, pypdfium2, fpdf; print('torins_core ok', torins_core.__file__)",
            capture=True,
        )
    )
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file()) / 1e6
    print(f"{OUT}: {size:.0f} MB")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
