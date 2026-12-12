import subprocess
import sys
from pathlib import Path


def test_real_mcp_stdio_subprocess_handshake_and_inspection() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "dna", "mcp", "test"],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert '"connection": "verified"' in completed.stdout
    assert '"inspection_classification": "Qt Widgets"' in completed.stdout


def test_real_mcp_tool_discovery_returns_only_approved_tools() -> None:
    completed = subprocess.run(
        [sys.executable, "-m", "dna", "mcp", "tools"],
        cwd=Path(__file__).parents[2],
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert '"tools": [' in completed.stdout
    assert "execute_requirement_batch" in completed.stdout
    assert "inspect_application" in completed.stdout
    assert "run_command" not in completed.stdout
