"""Enforce a memory ceiling before starting a native PDF or OCR tool."""

import os
import subprocess
import sys

MEMORY_LIMIT = 512 * 1024 * 1024
FILE_LIMIT = 32 * 1024 * 1024
ISOLATION_ERROR = 78
MEMORY_EXCEEDED = 79


def limit_posix():
    import resource

    limits = [(resource.RLIMIT_FSIZE, FILE_LIMIT), (resource.RLIMIT_CORE, 0)]
    if sys.platform != "darwin":
        limits.append((resource.RLIMIT_AS, MEMORY_LIMIT))
    for kind, maximum in limits:
        _, hard = resource.getrlimit(kind)
        bound = maximum if hard == resource.RLIM_INFINITY else min(maximum, hard)
        resource.setrlimit(kind, (bound, bound))


def darwin_resident_memory():
    from ctypes import CDLL, Structure, byref, c_int, c_ubyte, c_uint64, c_void_p, get_errno

    class RusageInfo(Structure):
        _fields_ = [("uuid", c_ubyte * 16), ("user_time", c_uint64), ("system_time", c_uint64),
                    ("package_wakeups", c_uint64), ("interrupt_wakeups", c_uint64), ("pageins", c_uint64),
                    ("wired_size", c_uint64), ("resident_size", c_uint64), ("physical_footprint", c_uint64),
                    ("start_time", c_uint64), ("exit_time", c_uint64)]

    get_usage = CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pid_rusage
    get_usage.argtypes = (c_int, c_int, c_void_p)
    get_usage.restype = c_int

    def resident_bytes(pid):
        usage = RusageInfo()
        if get_usage(pid, 0, byref(usage)):  # RUSAGE_INFO_V0
            raise OSError(get_errno(), "macOS could not measure converter memory")
        return usage.resident_size

    return resident_bytes


def darwin_process(command, resident_bytes, peak_bytes):
    # A Darwin process can already have more than 512 MiB of virtual mappings at startup.
    # Monitor the real resident set and check the kernel's recorded peak after exit.
    resident_bytes(os.getpid())
    with subprocess.Popen(command) as child:
        while child.poll() is None:
            try:
                over_limit = resident_bytes(child.pid) > MEMORY_LIMIT
            except OSError:
                if child.poll() is not None:
                    break
                child.kill()
                raise
            if over_limit:
                child.kill()
                return MEMORY_EXCEEDED
            try:
                child.wait(timeout=0.025)
            except subprocess.TimeoutExpired:
                continue
        return MEMORY_EXCEEDED if peak_bytes() > MEMORY_LIMIT else child.returncode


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
        if sys.platform == "darwin":
            import resource

            def peak_bytes():
                return resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss

            return darwin_process(command, darwin_resident_memory(), peak_bytes)
    except (AttributeError, ImportError, OSError, ValueError):
        return ISOLATION_ERROR
    if os.name == "nt":
        # CREATE_NO_WINDOW needs explicit standard handles for the native child.
        return subprocess.call(command, stdin=sys.stdin, stdout=sys.stdout, stderr=sys.stderr,
                               creationflags=subprocess.CREATE_NO_WINDOW)
    os.execv(command[0], command)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
