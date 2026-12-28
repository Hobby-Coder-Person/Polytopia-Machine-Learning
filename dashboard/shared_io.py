"""Reads that do not block a training run's file deletions.

On Windows a file opened by Python's open() lacks FILE_SHARE_DELETE, so while
the dashboard reads it a training process cannot delete it (housekeeping of old
checkpoints and logs fails with WinError 32). Opening with full sharing allows
that. It does NOT make os.replace onto an open file succeed (MoveFileExW still
refuses); artifact_io.replace retries for that case. Together they keep a long
run from failing because the dashboard happened to read at the wrong moment.
"""
import os

if os.name == 'nt':
    import ctypes
    import msvcrt
    from ctypes import wintypes

    _kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    _create = _kernel.CreateFileW
    _create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                        wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    _create.restype = wintypes.HANDLE
    _close = _kernel.CloseHandle
    GENERIC_READ, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL = 0x80000000, 3, 0x80
    SHARE_ALL = 0x1 | 0x2 | 0x4          # read | write | delete (allows replace and rename)
    INVALID = wintypes.HANDLE(-1).value

    def open_shared(path):
        handle = _create(str(path), GENERIC_READ, SHARE_ALL, None, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, None)
        if handle == INVALID or handle is None:
            error = ctypes.get_last_error()
            if error in (2, 3):
                raise FileNotFoundError(2, 'No such file', str(path))
            raise OSError(error, ctypes.FormatError(error), str(path))
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDONLY | os.O_BINARY)
        except Exception:
            _close(handle)
            raise
        return os.fdopen(fd, 'rb')
else:
    def open_shared(path):
        return open(path, 'rb')


def read_bytes(path):
    with open_shared(path) as source:
        return source.read()


def read_text(path, encoding='utf-8'):
    return read_bytes(path).decode(encoding, errors='replace')
