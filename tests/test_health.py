"""Unit test for the /health Lambda (runs locally, no AWS needed)."""

import json
import sys
from pathlib import Path

# Let Python find src/health/app.py.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src" / "health"))

import app  # noqa: E402


def test_health_returns_ok():
    response = app.handler({}, None)
    assert response["statusCode"] == 200
    assert json.loads(response["body"]) == {"ok": True}
