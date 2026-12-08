"""Run evaluation workers with bounded output collection and process-tree cleanup."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile


def run_worker(command, *, cwd, timeout, env=None):
    """Return a CompletedProcess or raise TimeoutExpired with retained output.

    On Windows a base-interpreter guard owns a kill-on-close job. A member
    enters that job before launching the virtual-environment worker. Killing
    the guard closes the job and terminates the worker tree, including the venv
    launcher. POSIX uses a new process group. Output files avoid inherited pipe
    handles keeping communicate() blocked after a timeout.
    """
    if os.name == "nt":
        command = [getattr(sys, "_base_executable", sys.executable), str(Path(__file__).resolve()), "--guard", *command]
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
        process = subprocess.Popen(command, cwd=cwd, env=env, stdout=output, stderr=error,
            start_new_session=os.name != "nt")
        try:
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    process.kill()
                else:
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()
                output.seek(0)
                error.seek(0)
                raise subprocess.TimeoutExpired(command, timeout, output=output.read(), stderr=error.read()) from None
            output.seek(0)
            error.seek(0)
            return subprocess.CompletedProcess(command, process.returncode, output.read(), error.read())
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def windows_job(command, name=None):
    """The guard owns the job; its member enters it before launching work."""
    import ctypes
    from ctypes import wintypes
    from uuid import uuid4

    class BasicLimits(ctypes.Structure):
        _fields_ = [("process_time", ctypes.c_int64), ("job_time", ctypes.c_int64),
            ("flags", wintypes.DWORD), ("minimum_working_set", ctypes.c_size_t),
            ("maximum_working_set", ctypes.c_size_t), ("active_process_limit", wintypes.DWORD),
            ("affinity", ctypes.c_size_t), ("priority_class", wintypes.DWORD), ("scheduling_class", wintypes.DWORD)]

    class IoCounters(ctypes.Structure):
        _fields_ = [(name, ctypes.c_uint64) for name in ("reads", "writes", "others", "read_bytes", "write_bytes", "other_bytes")]

    class ExtendedLimits(ctypes.Structure):
        _fields_ = [("basic", BasicLimits), ("io", IoCounters), ("process_memory", ctypes.c_size_t),
            ("job_memory", ctypes.c_size_t), ("peak_process_memory", ctypes.c_size_t), ("peak_job_memory", ctypes.c_size_t)]

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.OpenJobObjectW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
    kernel.OpenJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job_name = name or ("JarvisEvaluation-" + uuid4().hex)
    job = (kernel.OpenJobObjectW(0x0001, False, job_name) if name
           else kernel.CreateJobObjectW(None, job_name))
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if name:
            if not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
                raise ctypes.WinError(ctypes.get_last_error())
            # The outer guard alone owns the job's lifetime.
            kernel.CloseHandle(job)
            job = None
            return subprocess.call(command)
        limits = ExtendedLimits()
        limits.basic.flags = 0x00002000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        member = [sys.executable, str(Path(__file__).resolve()), "--member", job_name, *command]
        return subprocess.call(member)
    finally:
        if job:
            kernel.CloseHandle(job)


if __name__ == "__main__":
    if os.name != "nt" or len(sys.argv) < 3 or sys.argv[1] not in {"--guard", "--member"}:
        raise SystemExit("This entry point is reserved for the Windows worker guard")
    raise SystemExit(windows_job(sys.argv[3:], sys.argv[2]) if sys.argv[1] == "--member" else windows_job(sys.argv[2:]))
