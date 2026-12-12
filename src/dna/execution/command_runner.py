import os
import subprocess
import threading
import time
from pathlib import Path
from typing import BinaryIO

from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.execution.models import CommandResult


class CommandRunner:
    def __init__(self, timeout: float = 10, max_output_bytes: int = 1_048_576) -> None:
        self.timeout = timeout
        self.max_output_bytes = max_output_bytes

    def run(
        self,
        executable: str,
        args: list[str] | None = None,
        cwd: Path | None = None,
        env: dict[str, str] | None = None,
    ) -> CommandResult:
        argv = [executable, *(args or [])]
        start = time.monotonic()
        try:
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
            )
        except OSError as exc:
            raise CommandExecutionError(f"Unable to execute {executable}: {exc}") from exc

        assert process.stdout is not None and process.stderr is not None
        stdout = bytearray()
        stderr = bytearray()

        def drain(stream: BinaryIO, captured: bytearray) -> None:
            while chunk := stream.read(8192):
                remaining = self.max_output_bytes - len(captured)
                if remaining > 0:
                    captured.extend(chunk[:remaining])

        readers = [
            threading.Thread(target=drain, args=(process.stdout, stdout), daemon=True),
            threading.Thread(target=drain, args=(process.stderr, stderr), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            returncode = process.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired as exc:
            process.kill()
            process.wait()
            for reader in readers:
                reader.join()
            raise CommandTimeoutError(
                f"Command timed out after {self.timeout}s: {executable}",
                stdout.decode(errors="replace"),
                stderr.decode(errors="replace"),
            ) from exc
        except KeyboardInterrupt:
            process.kill()
            process.wait()
            for reader in readers:
                reader.join()
            raise
        for reader in readers:
            reader.join()

        return CommandResult(
            argv,
            returncode,
            stdout.decode(errors="replace"),
            stderr.decode(errors="replace"),
            time.monotonic() - start,
        )
