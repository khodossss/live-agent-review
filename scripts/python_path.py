"""Print the path of the interpreter that runs this, if it is new enough.

Kept to syntax that any Python 3 reads. Of a virtual environment the interpreter
behind it is printed: it starts faster and outlives the environment.
"""

import sys

if sys.version_info < (3, 12):  # noqa: UP036
    sys.exit(1)
path = getattr(sys, "_base_executable", "") or sys.executable
if sys.platform == "win32":
    path = path.replace("\\", "/")
sys.stdout.buffer.write(path.encode("utf-8") + b"\n")
