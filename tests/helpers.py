"""Load a Lambda's app.py by folder name.

Every Lambda's file is called app.py, so a normal `import app` would mix
them up. This loads each one under its own name instead.
"""

import importlib.util
import os
import sys
from pathlib import Path

# boto3 clients are created when a module loads; give them a region.
os.environ.setdefault("AWS_REGION", "ap-southeast-2")
os.environ.setdefault("AWS_DEFAULT_REGION", "ap-southeast-2")

# Unit tests must never reach the real AWS account. These dummy values
# (not real keys) replace your aws login session while tests run, so any
# accidental AWS call fails instead of touching real resources.
os.environ["AWS_ACCESS_KEY_ID"] = "testing"
os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
os.environ.pop("AWS_SESSION_TOKEN", None)
os.environ.pop("AWS_PROFILE", None)

SRC = Path(__file__).resolve().parent.parent / "src"


def add_to_path(folder):
    """Let tests import a Lambda's helper modules (e.g. process/sanity.py)."""
    path = str(SRC / folder)
    if path not in sys.path:
        sys.path.insert(0, path)


def load_lambda(folder):
    add_to_path(folder)
    spec = importlib.util.spec_from_file_location(f"{folder}_app", SRC / folder / "app.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module
