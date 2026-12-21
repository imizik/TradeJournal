"""Imported by Python at start-up in every sandbox process (the units put this folder on PYTHONPATH).

Outside the sandbox (no TJ_SANDBOX=true) it does nothing. Inside it installs the network guard
and the AI record/replay layer before any app code runs; app/main.py refuses to start the
sandbox API unless the guard reports itself on.
"""

import os

if os.environ.get("TJ_SANDBOX") == "true":
    import sandbox_guard

    sandbox_guard.install()
