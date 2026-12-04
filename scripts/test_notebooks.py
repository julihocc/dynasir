#!/usr/bin/env python3
"""
Execute the example notebooks and report which ones fail.

Usage:
    python scripts/test_notebooks.py                  # every notebook under examples/
    python scripts/test_notebooks.py NOTEBOOK [...]   # only the given notebooks
    python scripts/test_notebooks.py --timeout 300    # seconds allowed per cell

The notebooks are found by searching examples/, so a new or renamed notebook
is tested without editing this script. Each notebook runs in its own folder,
as Jupyter runs it, on a kernel of the Python interpreter that runs this
script. The notebooks run in a temporary copy of examples/, so the files they
write do not change the repository. A notebook that fails only because an optional forecasting backend is
not installed (Prophet, pmdarima) is reported as skipped, not failed.

Exit status: 1 if any notebook fails, 0 otherwise.
"""
import argparse
import re
import shutil
import sys
import tempfile
import time
from pathlib import Path
from typing import List, Optional, Tuple

import nbformat
from jupyter_client.kernelspec import KernelSpec
from jupyter_client.manager import KernelManager
from nbclient import NotebookClient
from nbclient.exceptions import CellExecutionError, CellTimeoutError

REPO_ROOT = Path(__file__).resolve().parent.parent
EXAMPLES_DIR = REPO_ROOT / "examples"

# Modules of the optional extras (pip install "dynasir[all]")
OPTIONAL_MODULES = {"prophet", "pmdarima"}

MISSING_MODULE = re.compile(r"No module named '([\w.]+)'")
ANSI_ESCAPE = re.compile(r"\x1b\[[0-9;]*m")
ERROR_TAIL_LINES = 30


def find_notebooks() -> List[Path]:
    """Return every notebook under examples/, checkpoints excluded."""
    return sorted(
        path
        for path in EXAMPLES_DIR.rglob("*.ipynb")
        if ".ipynb_checkpoints" not in path.parts
    )


def this_python_kernel_manager() -> KernelManager:
    """Kernel manager that starts its kernel with this script's interpreter.

    The installed "python3" kernel spec can point to another environment;
    building the spec from sys.executable avoids testing the wrong install.
    """
    manager = KernelManager()
    manager._kernel_spec = KernelSpec(
        argv=[sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
        display_name=f"Python ({sys.executable})",
        language="python",
    )
    return manager


def missing_optional_module(error_text: str) -> Optional[str]:
    """Return the optional module whose absence caused the error, if any."""
    match = MISSING_MODULE.search(error_text)
    if match and match.group(1).split(".")[0] in OPTIONAL_MODULES:
        return match.group(1)
    return None


def run_notebook(path: Path, timeout: int) -> Tuple[str, str]:
    """Execute one notebook.

    Returns:
        (status, detail): status is "passed", "skipped" or "failed"; detail
        explains a skip or holds the end of the error output.
    """
    try:
        notebook = nbformat.read(path, as_version=4)
    except Exception as error:  # invalid JSON or notebook schema
        return "failed", f"cannot read the notebook file: {error}"

    manager = this_python_kernel_manager()
    client = NotebookClient(
        notebook,
        km=manager,
        timeout=timeout,
        resources={"metadata": {"path": str(path.parent)}},
    )
    try:
        client.execute()
    except CellTimeoutError:
        return "failed", f"a cell ran longer than {timeout} seconds"
    except CellExecutionError as error:
        text = ANSI_ESCAPE.sub("", str(error))
        module = missing_optional_module(text)
        if module:
            return "skipped", f"optional module '{module}' is not installed"
        return "failed", "\n".join(text.splitlines()[-ERROR_TAIL_LINES:])
    except Exception as error:  # kernel failed to start or died
        return "failed", f"{type(error).__name__}: {error}"
    finally:
        # The client does not stop a kernel manager it was given
        if manager.has_kernel:
            manager.shutdown_kernel(now=True)
    return "passed", ""


def run_notebook_and_report(
    path: Path, work_copy: Path, timeout: int, results: dict
) -> None:
    """Run one notebook, from the copy of examples/ when it lies there."""
    name = path.relative_to(REPO_ROOT) if path.is_relative_to(REPO_ROOT) else path
    if path.is_relative_to(EXAMPLES_DIR):
        path = work_copy / path.relative_to(EXAMPLES_DIR)

    print(f"{name} ...", end=" ", flush=True)
    started = time.perf_counter()
    status, detail = run_notebook(path, timeout)
    elapsed = time.perf_counter() - started

    print(f"{status.upper()} ({elapsed:.1f} s)")
    if detail:
        print("\n".join(f"    {line}" for line in detail.splitlines()))
    results[status].append((name, detail))


def parse_arguments() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Execute the example notebooks and report failures."
    )
    parser.add_argument(
        "notebooks",
        nargs="*",
        type=Path,
        help="notebooks to run (default: every notebook under examples/)",
    )
    parser.add_argument(
        "--timeout",
        type=int,
        default=600,
        help="seconds allowed per cell (default: 600)",
    )
    return parser.parse_args()


def main() -> int:
    arguments = parse_arguments()
    notebooks = [path.resolve() for path in arguments.notebooks] or find_notebooks()

    missing = [path for path in notebooks if not path.is_file()]
    if missing:
        for path in missing:
            print(f"Notebook not found: {path}")
        return 1
    if not notebooks:
        print(f"No notebooks found under {EXAMPLES_DIR}")
        return 1

    print(f"Running {len(notebooks)} notebooks with {sys.executable}\n")
    results = {"passed": [], "skipped": [], "failed": []}

    with tempfile.TemporaryDirectory(prefix="dynasir-notebooks-") as scratch:
        work_copy = Path(scratch) / EXAMPLES_DIR.name
        shutil.copytree(
            EXAMPLES_DIR, work_copy, ignore=shutil.ignore_patterns(".ipynb_checkpoints")
        )
        for path in notebooks:
            run_notebook_and_report(path, work_copy, arguments.timeout, results)

    print("\n" + "=" * 60)
    print(
        f"Passed: {len(results['passed'])}   "
        f"Skipped: {len(results['skipped'])}   "
        f"Failed: {len(results['failed'])}"
    )
    for name, detail in results["skipped"]:
        print(f"  skipped  {name}: {detail}")
    for name, _ in results["failed"]:
        print(f"  failed   {name}")

    return 1 if results["failed"] else 0


if __name__ == "__main__":
    sys.exit(main())
