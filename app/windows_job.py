"""Close a private Windows job to terminate the runner and its descendants."""
import ctypes
from ctypes import wintypes as w

def attach(process):
    kernel=ctypes.WinDLL('kernel32',use_last_error=True)
    ptr=ctypes.c_size_t
    class Basic(ctypes.Structure):
        _fields_=[('per_process_time',ctypes.c_int64),('per_job_time',ctypes.c_int64),
                  ('flags',w.DWORD),('minimum',ptr),('maximum',ptr),('active',w.DWORD),
                  ('affinity',ptr),('priority',w.DWORD),('schedule',w.DWORD)]
    class Extended(ctypes.Structure):
        _fields_=[('basic',Basic),('io',ctypes.c_uint64*6),('memory',ptr*4)]
    kernel.CreateJobObjectW.argtypes=[w.LPVOID,w.LPCWSTR]
    kernel.CreateJobObjectW.restype=w.HANDLE
    kernel.SetInformationJobObject.argtypes=[w.HANDLE,ctypes.c_int,w.LPVOID,w.DWORD]
    kernel.AssignProcessToJobObject.argtypes=[w.HANDLE,w.HANDLE]
    kernel.CloseHandle.argtypes=[w.HANDLE]
    job=kernel.CreateJobObjectW(None,None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    info=Extended()
    info.basic.flags=0x2000
    try:
        if not kernel.SetInformationJobObject(job,9,ctypes.byref(info),ctypes.sizeof(info)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not kernel.AssignProcessToJobObject(job,process._handle):
            raise ctypes.WinError(ctypes.get_last_error())
    except BaseException:
        kernel.CloseHandle(job)
        raise
    return lambda:kernel.CloseHandle(job)
