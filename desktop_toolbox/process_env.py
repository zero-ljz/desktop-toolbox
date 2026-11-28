"""Keep frozen application libraries out of unrelated native processes."""

import os
import sys


def external_environment(library_directory=None):
    environment = os.environ.copy()
    if sys.platform == "linux":
        if getattr(sys, "frozen", False):
            original = environment.get("LD_LIBRARY_PATH_ORIG")
            if original is None:
                environment.pop("LD_LIBRARY_PATH", None)
            else:
                environment["LD_LIBRARY_PATH"] = original
            bundle = getattr(sys, "_MEIPASS", "")
            if bundle and environment.get("GI_TYPELIB_PATH") == os.path.join(bundle, "gi_typelibs"):
                environment.pop("GI_TYPELIB_PATH")
        if library_directory is not None:
            environment["LD_LIBRARY_PATH"] = os.pathsep.join(filter(None, (
                str(library_directory), environment.get("LD_LIBRARY_PATH", ""))))
    return environment
