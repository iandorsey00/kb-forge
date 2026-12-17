"""Enforce a memory ceiling before starting a native PDF or OCR tool."""

import os
import subprocess
import sys

MEMORY_LIMIT = 512 * 1024 * 1024
FILE_LIMIT = 32 * 1024 * 1024
ISOLATION_ERROR = 78


def limit_posix():
    import resource

    for kind, maximum in (
        (resource.RLIMIT_AS, MEMORY_LIMIT), (resource.RLIMIT_FSIZE, FILE_LIMIT), (resource.RLIMIT_CORE, 0),
    ):
        _, hard = resource.getrlimit(kind)
        bound = maximum if hard == resource.RLIM_INFINITY else min(maximum, hard)
        resource.setrlimit(kind, (bound, bound))


def windows_job():
    from ctypes import Structure, WinDLL, WinError, byref, c_longlong, c_size_t, c_ulonglong, sizeof
    from ctypes import wintypes as w

    class BasicLimits(Structure):
        _fields_ = [
            ("process_time", c_longlong), ("job_time", c_longlong), ("flags", w.DWORD),
            ("min_working_set", c_size_t), ("max_working_set", c_size_t), ("process_count", w.DWORD),
            ("affinity", c_size_t), ("priority", w.DWORD), ("scheduling", w.DWORD),
        ]

    class IOCounters(Structure):
        _fields_ = [(field, c_ulonglong) for field in
                    ("reads", "writes", "other", "read_bytes", "written_bytes", "other_bytes")]

    class ExtendedLimits(Structure):
        _fields_ = [
            ("basic", BasicLimits), ("io", IOCounters), ("process_memory", c_size_t), ("job_memory", c_size_t),
            ("peak_process_memory", c_size_t), ("peak_job_memory", c_size_t),
        ]

    kernel = WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (w.LPVOID, w.LPCWSTR)
    kernel.CreateJobObjectW.restype = w.HANDLE
    kernel.GetCurrentProcess.restype = w.HANDLE
    kernel.SetInformationJobObject.argtypes = (w.HANDLE, w.INT, w.LPVOID, w.DWORD)
    kernel.AssignProcessToJobObject.argtypes = (w.HANDLE, w.HANDLE)
    kernel.CloseHandle.argtypes = (w.HANDLE,)
    handle = kernel.CreateJobObjectW(None, None)
    if not handle:
        raise WinError()
    limits = ExtendedLimits()
    # Limit the job's committed memory and terminate it if the wrapper is killed.
    limits.basic.flags = 0x200 | 0x2000  # JOB_OBJECT_LIMIT_JOB_MEMORY | JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    limits.job_memory = MEMORY_LIMIT
    if not (kernel.SetInformationJobObject(handle, 9, byref(limits), sizeof(limits))
            and kernel.AssignProcessToJobObject(handle, kernel.GetCurrentProcess())):
        error = WinError()
        kernel.CloseHandle(handle)
        raise error
    # The wrapper owns this non-inheritable handle until it exits.
    return handle


def main(command):
    try:
        if os.name == "nt":
            windows_job()
        else:
            limit_posix()
    except (AttributeError, ImportError, OSError, ValueError):
        return ISOLATION_ERROR
    if os.name == "nt":
        return subprocess.call(command, creationflags=subprocess.CREATE_NO_WINDOW)
    os.execv(command[0], command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
