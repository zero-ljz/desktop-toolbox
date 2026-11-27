"""Windowed entry point for packaged builds."""

import multiprocessing
import os
import sys
from pathlib import Path


if __name__ == "__main__":
    # The inference libraries also use the C runtime's stdout/stderr descriptors.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w")
        os.dup2(sys.stdout.fileno(), 1)
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w")
        os.dup2(sys.stderr.fileno(), 2)

    multiprocessing.freeze_support()

    from desktop_toolbox.__main__ import main

    if sys.platform == "win32":
        main(model_dir=Path(sys.executable).parent / "data" / "models")
    else:
        main()
