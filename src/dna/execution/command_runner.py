import ctypes
import os
import subprocess
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import BinaryIO

from dna.core.exceptions import CommandExecutionError, CommandTimeoutError
from dna.execution.models import CommandResult


class _IOCounters(ctypes.Structure):
    _fields_ = [
        (name, ctypes.c_ulonglong)
        for name in (
            "read_operations",
            "write_operations",
            "other_operations",
            "read_bytes",
            "write_bytes",
            "other_bytes",
        )
    ]


class _BasicLimitInformation(ctypes.Structure):
    _fields_ = [
        ("per_process_user_time_limit", ctypes.c_longlong),
        ("per_job_user_time_limit", ctypes.c_longlong),
        ("limit_flags", ctypes.c_ulong),
        ("minimum_working_set_size", ctypes.c_size_t),
        ("maximum_working_set_size", ctypes.c_size_t),
        ("active_process_limit", ctypes.c_ulong),
        ("affinity", ctypes.c_size_t),
        ("priority_class", ctypes.c_ulong),
        ("scheduling_class", ctypes.c_ulong),
    ]


class _ExtendedLimitInformation(ctypes.Structure):
    _fields_ = [
        ("basic_limit_information", _BasicLimitInformation),
        ("io_info", _IOCounters),
        ("process_memory_limit", ctypes.c_size_t),
        ("job_memory_limit", ctypes.c_size_t),
        ("peak_process_memory_used", ctypes.c_size_t),
        ("peak_job_memory_used", ctypes.c_size_t),
    ]


class _BasicAccountingInformation(ctypes.Structure):
    _fields_ = [
        ("total_user_time", ctypes.c_longlong),
        ("total_kernel_time", ctypes.c_longlong),
        ("this_period_user_time", ctypes.c_longlong),
        ("this_period_kernel_time", ctypes.c_longlong),
        ("total_page_fault_count", ctypes.c_ulong),
        ("total_processes", ctypes.c_ulong),
        ("active_processes", ctypes.c_ulong),
        ("total_terminated_processes", ctypes.c_ulong),
    ]


class _WindowsProcessJob:
    """Own and bound the launched command tree without touching unrelated processes."""

    def __init__(self) -> None:
        self._kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._ntdll = ctypes.WinDLL("ntdll")
        self._kernel32.CreateJobObjectW.argtypes = [wintypes.LPVOID, wintypes.LPCWSTR]
        self._kernel32.CreateJobObjectW.restype = wintypes.HANDLE
        self._kernel32.SetInformationJobObject.argtypes = [
            wintypes.HANDLE,
            wintypes.INT,
            wintypes.LPVOID,
            wintypes.DWORD,
        ]
        self._kernel32.SetInformationJobObject.restype = wintypes.BOOL
        self._kernel32.QueryInformationJobObject.argtypes = [
            wintypes.HANDLE,
            wintypes.INT,
            wintypes.LPVOID,
            wintypes.DWORD,
            ctypes.POINTER(wintypes.DWORD),
        ]
        self._kernel32.QueryInformationJobObject.restype = wintypes.BOOL
        self._kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self._kernel32.AssignProcessToJobObject.restype = wintypes.BOOL
        self._kernel32.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
        self._kernel32.TerminateJobObject.restype = wintypes.BOOL
        self._kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        self._kernel32.WaitForSingleObject.restype = wintypes.DWORD
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._ntdll.NtResumeProcess.argtypes = [wintypes.HANDLE]
        self._ntdll.NtResumeProcess.restype = wintypes.LONG
        self._handle = self._kernel32.CreateJobObjectW(None, None)
        if not self._handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObjectW failed")
        limits = _ExtendedLimitInformation()
        limits.basic_limit_information.limit_flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not self._kernel32.SetInformationJobObject(
            self._handle, 9, ctypes.byref(limits), ctypes.sizeof(limits)
        ):
            self.close()
            raise OSError(ctypes.get_last_error(), "SetInformationJobObject failed")

    def assign_and_resume(self, process: subprocess.Popen[bytes]) -> bool:
        assigned = bool(
            self._kernel32.AssignProcessToJobObject(self._handle, process._handle)  # type: ignore[attr-defined]
        )
        if not assigned:
            error = ctypes.get_last_error()
            self.close()
            raise OSError(error, "AssignProcessToJobObject failed")
        status = self._ntdll.NtResumeProcess(process._handle)  # type: ignore[attr-defined]
        if status != 0:
            self.terminate()
            self.close()
            raise OSError(status, "NtResumeProcess failed")
        return True

    def terminate(self) -> None:
        if self._handle:
            self._kernel32.TerminateJobObject(self._handle, 1)

    def wait_empty(self, timeout_seconds: float) -> bool:
        """Wait a bounded interval for every process owned by this job to exit."""
        deadline = time.monotonic() + max(0, timeout_seconds)
        while self._handle:
            accounting = _BasicAccountingInformation()
            returned = wintypes.DWORD()
            if not self._kernel32.QueryInformationJobObject(
                self._handle,
                1,
                ctypes.byref(accounting),
                ctypes.sizeof(accounting),
                ctypes.byref(returned),
            ):
                return False
            if accounting.active_processes == 0:
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return False
            wait_ms = max(1, min(int(remaining * 1000), 25))
            self._kernel32.WaitForSingleObject(self._handle, wait_ms)
        return True

    def close(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


def _windows_job() -> _WindowsProcessJob | None:
    if os.name != "nt":
        return None
    try:
        return _WindowsProcessJob()
    except OSError as exc:
        raise CommandExecutionError(
            f"Unable to create owned process-tree cleanup for Windows command: {exc}",
            errno=exc.errno,
            winerror=getattr(exc, "winerror", None),
        ) from exc


def _cancel_reader_io(reader: threading.Thread) -> None:
    """Cancel a stuck synchronous pipe read so cleanup cannot block on stream.close."""
    if os.name != "nt" or reader.native_id is None:
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenThread.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel32.OpenThread.restype = wintypes.HANDLE
    kernel32.CancelSynchronousIo.argtypes = [wintypes.HANDLE]
    kernel32.CancelSynchronousIo.restype = wintypes.BOOL
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    kernel32.CloseHandle.restype = wintypes.BOOL
    handle = kernel32.OpenThread(0x0001, False, reader.native_id)  # THREAD_TERMINATE
    if not handle:
        return
    try:
        kernel32.CancelSynchronousIo(handle)
    finally:
        kernel32.CloseHandle(handle)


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
        job = _windows_job()
        creationflags = 0
        if os.name == "nt":
            creationflags = subprocess.CREATE_NO_WINDOW
            if job is not None:
                creationflags |= 0x00000004  # CREATE_SUSPENDED
        try:
            process = subprocess.Popen(
                argv,
                cwd=cwd,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                shell=False,
                creationflags=creationflags,
            )
        except OSError as exc:
            if job is not None:
                job.close()
            raise CommandExecutionError(
                f"Unable to execute {executable}: {exc}",
                executable=executable,
                errno=exc.errno,
                winerror=getattr(exc, "winerror", None),
            ) from exc

        if job is not None:
            process_job = job
            try:
                if not process_job.assign_and_resume(process):
                    job = None
            except OSError as exc:
                try:
                    process.kill()
                    process.wait(timeout=5)
                except (OSError, subprocess.TimeoutExpired):
                    pass
                process_job.close()
                raise CommandExecutionError(
                    f"Unable to initialize process-tree cleanup for {executable}: {exc}",
                    executable=executable,
                    errno=exc.errno,
                    winerror=getattr(exc, "winerror", None),
                ) from exc

        assert process.stdout is not None and process.stderr is not None
        stdout_stream = process.stdout
        stderr_stream = process.stderr
        stdout = bytearray()
        stderr = bytearray()

        def drain(stream: BinaryIO, captured: bytearray) -> None:
            try:
                while chunk := stream.read(8192):
                    remaining = self.max_output_bytes - len(captured)
                    if remaining > 0:
                        captured.extend(chunk[:remaining])
            except (OSError, ValueError):
                return

        def stop_and_join() -> tuple[bool, bool, bool]:
            process_tree_exited = True
            try:
                if job is not None:
                    job.terminate()
                    process_tree_exited = job.wait_empty(3)
                else:
                    process.kill()
            except (OSError, AttributeError):
                pass
            process_exited = False
            try:
                process.wait(timeout=5)
                process_exited = True
            except subprocess.TimeoutExpired as exc:
                raise CommandExecutionError(
                    f"Timed-out process did not terminate after kill: {executable}",
                    executable=executable,
                ) from exc
            for reader in readers:
                reader.join(timeout=0.5)
            if any(reader.is_alive() for reader in readers):
                for reader in readers:
                    if reader.is_alive():
                        _cancel_reader_io(reader)
                for reader in readers:
                    reader.join(timeout=1)
            readers_exited = not any(reader.is_alive() for reader in readers)
            if readers_exited:
                stdout_stream.close()
                stderr_stream.close()
            return process_exited, readers_exited, process_tree_exited

        readers = [
            threading.Thread(target=drain, args=(stdout_stream, stdout), daemon=True),
            threading.Thread(target=drain, args=(stderr_stream, stderr), daemon=True),
        ]
        for reader in readers:
            reader.start()
        try:
            returncode = process.wait(timeout=self.timeout)
            remaining = max(0.0, self.timeout - (time.monotonic() - start))
            if job is not None and not job.wait_empty(remaining):
                raise subprocess.TimeoutExpired(argv, self.timeout)
            remaining = max(0.0, self.timeout - (time.monotonic() - start))
            for reader in readers:
                reader.join(timeout=remaining)
            if any(reader.is_alive() for reader in readers):
                raise subprocess.TimeoutExpired(argv, self.timeout)
        except subprocess.TimeoutExpired as exc:
            process_exited, readers_exited, process_tree_exited = stop_and_join()
            timeout_error = CommandTimeoutError(
                f"Command timed out after {self.timeout}s: {executable}",
                stdout.decode(errors="replace"),
                stderr.decode(errors="replace"),
                executable=executable,
                duration_seconds=time.monotonic() - start,
                process_exited=process_exited,
                process_tree_exited=process_tree_exited,
                readers_exited=readers_exited,
            )
            raise timeout_error from exc
        except KeyboardInterrupt:
            stop_and_join()
            raise
        finally:
            if job is not None:
                job.close()

        for reader in readers:
            reader.join(timeout=1)
        if any(reader.is_alive() for reader in readers):
            for reader in readers:
                if reader.is_alive():
                    _cancel_reader_io(reader)
            for reader in readers:
                reader.join(timeout=1)
        readers_exited = not any(reader.is_alive() for reader in readers)
        if readers_exited:
            stdout_stream.close()
            stderr_stream.close()

        return CommandResult(
            argv,
            returncode,
            stdout.decode(errors="replace"),
            stderr.decode(errors="replace"),
            time.monotonic() - start,
        )
