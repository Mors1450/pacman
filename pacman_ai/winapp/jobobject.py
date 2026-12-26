"""Windows Job Objects: real limits for code Pakman runs in its sandbox.

A job is a kernel container for processes. A process put into the job (and everything it starts afterwards) gets:
  * a memory cap per process and for the whole job (it gets out-of-memory errors instead of eating the PC),
  * a cap on how many processes can run at once (no fork bombs),
  * UI restrictions: no clipboard read/write, no switching desktops, no logging off/shutting down, no changing system settings or
    display settings, no global atoms, no handles to other programs' windows,
  * kill-on-close: when Pakman closes the job handle every process still in it is ended, including grandchildren.
It does NOT isolate files or the network; the sandbox says so and running code still asks you first."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

JobObjectBasicUIRestrictions = 4
JobObjectExtendedLimitInformation = 9

LIMIT_ACTIVE_PROCESS = 0x8
LIMIT_PROCESS_MEMORY = 0x100
LIMIT_JOB_MEMORY = 0x200
LIMIT_DIE_ON_UNHANDLED_EXCEPTION = 0x400
LIMIT_KILL_ON_JOB_CLOSE = 0x2000

UI_HANDLES, UI_READCLIPBOARD, UI_WRITECLIPBOARD, UI_SYSTEMPARAMETERS = 0x1, 0x2, 0x4, 0x8
UI_DISPLAYSETTINGS, UI_GLOBALATOMS, UI_DESKTOP, UI_EXITWINDOWS = 0x10, 0x20, 0x40, 0x80
UI_ALL = 0xFF


class _Basic(ctypes.Structure):
    _fields_ = [("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64), ("LimitFlags", wintypes.DWORD),
                ("MinimumWorkingSetSize", ctypes.c_size_t), ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD)]


class _Io(ctypes.Structure):
    _fields_ = [(n, ctypes.c_uint64) for n in ("ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
                                                "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class _Extended(ctypes.Structure):
    _fields_ = [("BasicLimitInformation", _Basic), ("IoInfo", _Io), ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
                ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t)]


class _Ui(ctypes.Structure):
    _fields_ = [("UIRestrictionsClass", wintypes.DWORD)]


def settings(mem_mb: int | None, max_processes: int) -> tuple[_Extended, _Ui]:
    """The two structures handed to Windows (pure: testable anywhere)."""
    ext = _Extended()
    flags = LIMIT_KILL_ON_JOB_CLOSE | LIMIT_DIE_ON_UNHANDLED_EXCEPTION | LIMIT_ACTIVE_PROCESS
    ext.BasicLimitInformation.ActiveProcessLimit = max(1, int(max_processes))
    if mem_mb:
        flags |= LIMIT_PROCESS_MEMORY | LIMIT_JOB_MEMORY
        ext.ProcessMemoryLimit = ext.JobMemoryLimit = int(mem_mb) * 1024 * 1024
    ext.BasicLimitInformation.LimitFlags = flags
    return ext, _Ui(UI_ALL)


class Job:
    """with Job(mem_mb=512) as job: job.add(popen) ... -> leaving the block ends anything still running in it."""

    def __init__(self, mem_mb: int | None = 1024, max_processes: int = 16, k32=None):
        self.k32 = k32 or ctypes.WinDLL("kernel32", use_last_error=True)
        self.k32.CreateJobObjectW.restype = wintypes.HANDLE
        self.k32.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
        self.k32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        self.k32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        self.k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.handle = self.k32.CreateJobObjectW(None, None)
        if not self.handle:
            raise OSError(ctypes.get_last_error(), "CreateJobObject failed")
        ext, ui = settings(mem_mb, max_processes)
        for cls, data in ((JobObjectExtendedLimitInformation, ext), (JobObjectBasicUIRestrictions, ui)):
            if not self.k32.SetInformationJobObject(self.handle, cls, ctypes.byref(data), ctypes.sizeof(data)):
                err = ctypes.get_last_error()
                self.close()
                raise OSError(err, "SetInformationJobObject failed")

    def add(self, proc) -> None:
        """Put a started subprocess.Popen into the job. Raises OSError if Windows refuses (the caller then kills the process)."""
        if not self.k32.AssignProcessToJobObject(self.handle, int(proc._handle)):
            raise OSError(ctypes.get_last_error(), "AssignProcessToJobObject failed")

    def close(self) -> None:
        if self.handle:
            self.k32.CloseHandle(self.handle)                  # kill-on-close: ends every process still in the job
            self.handle = None

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
