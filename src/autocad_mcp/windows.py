"""Windows/COM boundary. All functions are called on the server's one STA thread."""
import ctypes
from ctypes import wintypes

PROGID = "AutoCAD.Application.24.3"


def acad_process_ids():
    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_size_t),
                    ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
                    ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", wintypes.LONG),
                    ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260)]
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    kernel.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    kernel.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(Entry)]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.CreateToolhelp32Snapshot(2, 0)
    if handle == ctypes.c_void_p(-1).value:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(entry)
        ids = []
        success = kernel.Process32FirstW(handle, ctypes.byref(entry))
        while success:
            if entry.szExeFile.casefold() == "acad.exe":
                ids.append(int(entry.th32ProcessID))
            success = kernel.Process32NextW(handle, ctypes.byref(entry))
        if ctypes.get_last_error() not in (0, 18):
            raise ctypes.WinError(ctypes.get_last_error())
        return ids
    finally:
        kernel.CloseHandle(handle)


def attach():
    from win32com.client import GetActiveObject
    return GetActiveObject(PROGID)


def process_id(app):
    import win32process
    return win32process.GetWindowThreadProcessId(int(app.HWND))[1]


def doubles(values):
    import pythoncom
    from win32com.client import VARIANT
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_R8, tuple(float(x) for x in values))


def dispatch_array(objects):
    """AppendOuterLoop requires a SAFEARRAY of IDispatch, not doubles/variants."""
    import pythoncom
    from win32com.client import VARIANT
    return VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_DISPATCH, tuple(objects))
