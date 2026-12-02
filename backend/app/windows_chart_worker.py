"""Keep the chart renderer and its browser descendants in one Windows job."""

import ctypes
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path


def run_windows_chart_worker(command, payload, output, timeout, env, cwd):
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel.TerminateJobObject.argtypes = [wintypes.HANDLE, wintypes.UINT]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    # Popen starts immediately on Windows. Wait for assignment before launching
    # anything that could spawn a browser outside the job. Read only the gate
    # byte. A private regular file supplies the bounded payload so a renderer
    # that never reads stdin cannot block the parent's pipe write or timeout.
    launcher = (
        "import os, subprocess, sys\n"
        "if os.read(0, 1) != b'+': sys.exit(1)\n"
        "with open(sys.argv[1], 'rb') as source:\n"
        "    sys.exit(subprocess.call(sys.argv[2:], stdin=source))"
    )
    try:
        source = Path(env["TEMP"]) / "input.json"
        with source.open("xb") as input_file:
            input_file.write(payload)
        with subprocess.Popen([sys.executable, "-I", "-S", "-c", launcher, str(source), *command],
                              creationflags=subprocess.CREATE_NO_WINDOW, cwd=cwd, env=env,
                              stdin=subprocess.PIPE, stdout=output, stderr=subprocess.DEVNULL) as child:
            if not kernel.AssignProcessToJobObject(job, int(child._handle)):
                raise ctypes.WinError(ctypes.get_last_error())
            try:
                child.communicate(b"+", timeout=timeout)
            finally:
                if not kernel.TerminateJobObject(job, 1):
                    raise ctypes.WinError(ctypes.get_last_error())
            if child.returncode:
                raise subprocess.CalledProcessError(child.returncode, command)
    finally:
        kernel.CloseHandle(job)
