"""Short-lived isolated extraction worker. No document paths or file writes."""

import sys
from io import BytesIO

from pypdf import PdfReader


def _limit_memory() -> None:
    # Apply limits to this disposable interpreter only, before parsing any input.
    budget = 384 * 1024 * 1024
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        from dna.execution.command_runner import _ExtendedLimitInformation

        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.CreateJobObjectW.restype = wintypes.HANDLE
        job = wintypes.HANDLE(kernel.CreateJobObjectW(None, None))
        limits = _ExtendedLimitInformation()
        limits.basic_limit_information.limit_flags = 0x100  # JOB_OBJECT_LIMIT_PROCESS_MEMORY
        limits.process_memory_limit = budget
        if (
            not job
            or not kernel.SetInformationJobObject(
                job, 9, ctypes.byref(limits), ctypes.sizeof(limits)
            )
            or not kernel.AssignProcessToJobObject(job, wintypes.HANDLE(-1))
        ):
            sys.exit(1)
        # Windows closes the job handle on interpreter exit.
    elif sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (budget, budget))


def main() -> None:
    _limit_memory()
    pdf = PdfReader(BytesIO(sys.stdin.buffer.read(5_000_001)), strict=True)
    if pdf.is_encrypted or not 1 <= len(pdf.pages) <= 30:
        sys.exit(1)
    remaining = 200_000
    for page in pdf.pages:
        text = page.extract_text().strip()
        remaining -= len(text) + 1
        if remaining < 0:
            sys.exit(1)
        if not text:
            sys.stdout.buffer.write(b"\f")
            return
        sys.stdout.buffer.write((text + "\n").encode())


if __name__ == "__main__":
    main()
