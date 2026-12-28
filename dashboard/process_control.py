"""Identify a Windows worker across dashboard restarts without trusting a reused PID."""
import ctypes
import os
import time


def process_identity(pid):
    if os.name!='nt': return None
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.OpenProcess.argtypes=[ctypes.c_ulong,ctypes.c_int,ctypes.c_ulong];k.OpenProcess.restype=ctypes.c_void_p
    k.GetProcessTimes.argtypes=[ctypes.c_void_p,*([ctypes.POINTER(ctypes.c_ulonglong)]*4)]
    k.GetExitCodeProcess.argtypes=[ctypes.c_void_p,ctypes.POINTER(ctypes.c_ulong)]
    k.CloseHandle.argtypes=[ctypes.c_void_p]
    handle=k.OpenProcess(0x1000,False,pid)
    if not handle: return None
    try:
        created,exited,kernel,user=(ctypes.c_ulonglong() for _ in range(4)); code=ctypes.c_ulong()
        if not k.GetProcessTimes(handle,*[ctypes.byref(v) for v in (created,exited,kernel,user)]): return None
        if not k.GetExitCodeProcess(handle,ctypes.byref(code)) or code.value!=259: return None
        return created.value
    finally: k.CloseHandle(handle)


class RecoveredWorker:
    def __init__(self,pid,identity): self.pid=pid;self.identity=identity
    def poll(self): return None if self.identity and process_identity(self.pid)==self.identity else 1
    def wait(self,timeout=15):
        deadline=time.monotonic()+timeout
        while self.poll() is None:
            if time.monotonic()>deadline: raise TimeoutError('Worker did not exit')
            time.sleep(.05)
        return 1
