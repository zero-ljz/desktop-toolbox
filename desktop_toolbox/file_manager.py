import os
import subprocess
import sys
from pathlib import Path

from .process_env import external_environment


def show_in_file_manager(path, *, select=True):
    if sys.platform == "darwin":
        args = ["-R"] if select else []
        subprocess.run(["/usr/bin/open", *args, str(path)], check=True)
    elif os.name == "nt":
        if select:
            explorer = Path(os.environ["SystemRoot"]) / "explorer.exe"
            subprocess.Popen(f'explorer.exe /select,"{path}"', executable=explorer)
        else:
            os.startfile(path)
    else:
        subprocess.Popen(["xdg-open", str(path.parent if select else path)], env=external_environment())
