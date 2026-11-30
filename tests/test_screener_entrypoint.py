"""Regression test for running Screen/screening.py as a direct script (via run_all.py)."""

import os
from pathlib import Path
import subprocess
import sys


def test_screener_script_sets_repo_root_on_sys_path_before_top_level_imports(tmp_path):
    """Running `python3 Screen/screening.py` puts Screen/ on sys.path[0], not repo root.

    Ensure repo-root imports (such as `notifications.telegram_notifier`) execute only
    after the repo root is added to sys.path.
    """
    repo_root = Path(__file__).resolve().parent.parent
    script_path = repo_root / "Screen" / "screening.py"
    screen_dir = script_path.parent

    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    probe = (
        "import pathlib, runpy, sys\n"
        f"repo_root = pathlib.Path({str(repo_root)!r}).resolve()\n"
        f"screen_dir = pathlib.Path({str(screen_dir)!r}).resolve()\n"
        "sys.path[:] = [str(screen_dir)] + [\n"
        "    p for p in sys.path\n"
        "    if p not in ('', str(repo_root), str(screen_dir))\n"
        "]\n"
        f"runpy.run_path({str(script_path)!r}, run_name='not_main')\n"
    )
    res = subprocess.run(
        [sys.executable, "-c", probe],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert res.returncode == 0, f"stderr:\n{res.stderr}\nstdout:\n{res.stdout}"
