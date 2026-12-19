import os
from pathlib import Path

# Where config/, runtime/ and strategies/ live. Defaults to the source checkout; set
# DESK_ROOT when the package is installed elsewhere (e.g. a non-editable install).
REPO_ROOT = Path(os.environ.get("DESK_ROOT") or Path(__file__).resolve().parents[4])
