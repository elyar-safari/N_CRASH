"""Windows kernel commit limit for the isolated research worker."""

import ctypes
from ctypes import wintypes
from time import monotonic, sleep


JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION = 1
JOB_OBJECT_EXTENDED_LIMIT_INFORMATION = 9
JOB_OBJECT_MEMORY_USAGE_INFORMATION = 28
JOB_OBJECT_LIMIT_JOB_MEMORY = 0x00000200
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000
JOB_PROCESS_ACCESS = 0x0101  # PROCESS_SET_QUOTA and PROCESS_TERMINATE
MIB = 2**20


class BasicLimit(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64), ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
        ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD), ("SchedulingClass", wintypes.DWORD),
    ]


class ExtendedLimit(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", BasicLimit), ("IoInfo", ctypes.c_uint64 * 6),
        ("ProcessMemoryLimit", ctypes.c_size_t), ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t), ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class BasicAccounting(ctypes.Structure):
    _fields_ = [(field, ctypes.c_int64) for field in (
        "TotalUserTime", "TotalKernelTime", "ThisPeriodTotalUserTime", "ThisPeriodTotalKernelTime")]
    _fields_ += [(field, wintypes.DWORD) for field in (
        "TotalPageFaultCount", "TotalProcesses", "ActiveProcesses", "TotalTerminatedProcesses")]


class MemoryUsage(ctypes.Structure):
    _fields_ = [("JobMemory", ctypes.c_uint64), ("PeakJobMemory", ctypes.c_uint64)]


class WorkerMemory:
    def __init__(self):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        self.create = kernel.CreateJobObjectW
        self.create.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
        self.create.restype = wintypes.HANDLE
        self.set_information = kernel.SetInformationJobObject
        self.set_information.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
        self.set_information.restype = wintypes.BOOL
        self.assign = kernel.AssignProcessToJobObject
        self.assign.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
        self.assign.restype = wintypes.BOOL
        self.current_process = kernel.GetCurrentProcess
        self.current_process.argtypes = ()
        self.current_process.restype = wintypes.HANDLE
        self.open_process = kernel.OpenProcess
        self.open_process.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
        self.open_process.restype = wintypes.HANDLE
        self.query_information = kernel.QueryInformationJobObject
        self.query_information.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                          ctypes.c_void_p)
        self.query_information.restype = wintypes.BOOL
        self.terminate = kernel.TerminateJobObject
        self.terminate.argtypes = (wintypes.HANDLE, wintypes.UINT)
        self.terminate.restype = wintypes.BOOL
        self.close_handle = kernel.CloseHandle
        self.close_handle.argtypes = (wintypes.HANDLE,)
        self.close_handle.restype = wintypes.BOOL
        self.handle = None
        self.mib = None
        self.child_only = False

    def configure(self, mib, *, child_pid=None):
        if self.mib == mib:
            return
        limit = ExtendedLimit()
        limit.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_JOB_MEMORY
        if child_pid is not None:
            limit.BasicLimitInformation.LimitFlags |= JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        limit.JobMemoryLimit = mib * MIB
        handle = self.handle or self.create(None, None)
        if not handle:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.set_information(handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                        ctypes.byref(limit), ctypes.sizeof(limit)):
                raise ctypes.WinError(ctypes.get_last_error())
            if self.handle is None:
                self._assign(handle, child_pid)
        except OSError:
            if self.handle is None:
                self.close_handle(handle)
            raise
        if self.handle is None:
            self.child_only = child_pid is not None
        self.handle, self.mib = handle, mib

    def _assign(self, handle, child_pid):
        process = self.current_process() if child_pid is None else self.open_process(JOB_PROCESS_ACCESS, False, child_pid)
        if not process:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            if not self.assign(handle, process):
                raise ctypes.WinError(ctypes.get_last_error())
        finally:
            if child_pid is not None:
                self.close_handle(process)

    def peak_commit(self):
        limit = ExtendedLimit()
        if self.handle and self.query_information(self.handle, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                                  ctypes.byref(limit), ctypes.sizeof(limit), None):
            return limit.PeakJobMemoryUsed
        return None

    def committed_memory(self):
        usage = MemoryUsage()
        if self.handle and self.query_information(self.handle, JOB_OBJECT_MEMORY_USAGE_INFORMATION,
                                                  ctypes.byref(usage), ctypes.sizeof(usage), None):
            return usage.JobMemory
        return None

    def current_commit_limit(self):
        limit = ExtendedLimit()
        if self.query_information(None, JOB_OBJECT_EXTENDED_LIMIT_INFORMATION,
                                  ctypes.byref(limit), ctypes.sizeof(limit), None):
            if limit.BasicLimitInformation.LimitFlags & JOB_OBJECT_LIMIT_JOB_MEMORY:
                return limit.JobMemoryLimit // MIB
        return None

    def close(self):
        if self.handle is not None:
            self.close_handle(self.handle)
            self.handle = None
            self.mib = None
            self.child_only = False

    def drain_children(self):
        """Terminate a child-only job and wait briefly for Windows accounting to drain."""
        if not self.child_only or not self.handle or not self.terminate(self.handle, 1):
            return False
        deadline = monotonic() + 1.5
        info = BasicAccounting()
        while self.query_information(self.handle, JOB_OBJECT_BASIC_ACCOUNTING_INFORMATION,
                                     ctypes.byref(info), ctypes.sizeof(info), None):
            if not info.ActiveProcesses:
                return True
            if monotonic() >= deadline:
                break
            sleep(.025)
        return False
