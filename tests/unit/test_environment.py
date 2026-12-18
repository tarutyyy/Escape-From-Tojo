import subprocess
import sys

import pytest


@pytest.mark.parametrize("service", ["collector", "reporter"])
def test_offline_entrypoint(service):
    result = subprocess.run(
        [sys.executable, "-m", f"tojo.{service}"],
        env={},
        text=True,
        capture_output=True,
        check=True,
    )
    assert "offline" in result.stdout
