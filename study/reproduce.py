"""Rebuild the empirical tables and figures from the archived sample."""
from pathlib import Path
import subprocess
import sys
ROOT=Path(__file__).resolve().parent
for script in ("research/prepare_data.py","research/estimate.py","research/did_contrast.py","research/method_checks.py",
               "research/compare_methods.py","research/context.py","research/iv_equations.py",
               "research/illustrations.py","research/event_monitor.py","research/event_screen.py"):
    print("Running",script,flush=True)
    subprocess.run([sys.executable,script],cwd=ROOT,check=True)
