"""Bound one Windows Office renderer before handing it any document bytes."""

import ctypes as c
import subprocess
from ctypes import wintypes as w
from threading import Event, Timer


class Limits(c.Structure):
    _fields_ = [
        ("ProcessTime", c.c_int64),
        ("JobTime", c.c_int64),
        ("Flags", w.DWORD),
        ("MinWorkingSet", c.c_size_t),
        ("MaxWorkingSet", c.c_size_t),
        ("ActiveProcesses", w.DWORD),
        ("Affinity", c.c_size_t),
        ("Priority", w.DWORD),
        ("SchedulingClass", w.DWORD),
        ("IO", c.c_uint64 * 6),
        ("ProcessMemory", c.c_size_t),
        ("JobMemory", c.c_size_t),
        ("PeakProcessMemory", c.c_size_t),
        ("PeakJobMemory", c.c_size_t),
    ]


def bounded(args, env, cwd, raw, timeout=75):
    from .office_container import renderer

    kernel = c.WinDLL("kernel32", use_last_error=True)

    def api(name, result, *types):
        fn = getattr(kernel, name)
        fn.argtypes = types
        fn.restype = result
        return fn

    create = api("CreateJobObjectW", w.HANDLE, w.LPVOID, w.LPCWSTR)
    close = api("CloseHandle", w.BOOL, w.HANDLE)
    configure = api(
        "SetInformationJobObject", w.BOOL, w.HANDLE, c.c_int, w.LPVOID, w.DWORD
    )
    job = create(None, None)
    if not job:
        raise c.WinError(c.get_last_error())
    try:
        # ACTIVE_PROCESS | JOB_MEMORY | KILL_ON_JOB_CLOSE
        limits = Limits(
            Flags=0x8 | 0x200 | 0x2000, ActiveProcesses=1, JobMemory=3 * 1024**3
        )
        if not configure(job, 9, c.byref(limits), c.sizeof(limits)):
            raise c.WinError(c.get_last_error())
        with renderer(args, env, job) as child:
            try:
                # Windows communicate() can block writing stdin before it checks timeout.
                expired = Event()

                def stop():
                    expired.set()
                    child.kill()

                watchdog = Timer(timeout, stop)
                watchdog.start()
                try:
                    output, _ = child.communicate(raw, timeout=timeout)
                finally:
                    watchdog.cancel()
                    watchdog.join()
                if expired.is_set():
                    raise subprocess.TimeoutExpired(args, timeout)
            except BaseException:
                child.kill()
                child.wait()
                raise
            if child.returncode:
                raise ValueError("隔离转换进程失败")
            return output
    finally:
        close(job)
