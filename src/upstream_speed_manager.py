from __future__ import annotations

import ctypes
import os
import platform
import shutil
import struct
import subprocess
import time
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path


# --------------------------------------------------------------------------- #
#  Constants                                                                    #
# --------------------------------------------------------------------------- #

_PROCESS_ALL_ACCESS = 0x001FFFFF
_MEM_COMMIT = 0x1000
_MEM_RESERVE = 0x2000
_MEM_RELEASE = 0x8000
_PAGE_READWRITE = 0x04
_INFINITE = 0xFFFFFFFF

_SRC_PATH = Path(__file__).with_name("speedhack.c")
_DLL_DIR = Path(__file__).resolve().parent / "native"


def _get_dll_search_dirs() -> list[Path]:
    """Return directories to search for the pre-compiled DLL."""
    import sys
    dirs = [_DLL_DIR]
    if getattr(sys, "frozen", False):
        # PyInstaller: DLL is bundled alongside the exe or in _MEIPASS
        dirs.insert(0, Path(sys._MEIPASS) / "native")
        dirs.insert(0, Path(sys.executable).parent / "native")
    return dirs

kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL
kernel32.VirtualAllocEx.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD,
]
kernel32.VirtualAllocEx.restype = ctypes.c_void_p
kernel32.VirtualFreeEx.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD,
]
kernel32.VirtualFreeEx.restype = wintypes.BOOL
kernel32.WriteProcessMemory.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.WriteProcessMemory.restype = wintypes.BOOL
kernel32.CreateRemoteThread.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.CreateRemoteThread.restype = wintypes.HANDLE
kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD
kernel32.GetExitCodeThread.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
kernel32.GetExitCodeThread.restype = wintypes.BOOL
kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
kernel32.GetModuleHandleW.restype = wintypes.HMODULE
kernel32.GetProcAddress.argtypes = [wintypes.HMODULE, wintypes.LPCSTR]
kernel32.GetProcAddress.restype = ctypes.c_void_p
kernel32.CreateFileMappingW.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD,
    wintypes.DWORD, wintypes.DWORD, wintypes.LPCWSTR,
]
kernel32.CreateFileMappingW.restype = wintypes.HANDLE
kernel32.MapViewOfFile.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t,
]
kernel32.MapViewOfFile.restype = ctypes.c_void_p
kernel32.UnmapViewOfFile.argtypes = [ctypes.c_void_p]
kernel32.UnmapViewOfFile.restype = wintypes.BOOL
kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
kernel32.ReadProcessMemory.argtypes = [
    wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
    ctypes.POINTER(ctypes.c_size_t),
]
kernel32.ReadProcessMemory.restype = wintypes.BOOL
kernel32.GetModuleHandleA.argtypes = [wintypes.LPCSTR]
kernel32.GetModuleHandleA.restype = wintypes.HMODULE
kernel32.LoadLibraryA.argtypes = [wintypes.LPCSTR]
kernel32.LoadLibraryA.restype = wintypes.HMODULE

try:
    kernel32.IsWow64Process.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.BOOL)]
    kernel32.IsWow64Process.restype = wintypes.BOOL
except AttributeError:
    pass

kernel32.CreateEventW.argtypes = [
    ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR,
]
kernel32.CreateEventW.restype = wintypes.HANDLE
kernel32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
kernel32.OpenEventW.restype = wintypes.HANDLE
kernel32.SetEvent.argtypes = [wintypes.HANDLE]
kernel32.SetEvent.restype = wintypes.BOOL
kernel32.DuplicateHandle.argtypes = [
    wintypes.HANDLE, wintypes.HANDLE, wintypes.HANDLE,
    ctypes.POINTER(wintypes.HANDLE), wintypes.DWORD, wintypes.BOOL, wintypes.DWORD,
]
kernel32.DuplicateHandle.restype = wintypes.BOOL
kernel32.GetCurrentProcess.argtypes = []
kernel32.GetCurrentProcess.restype = wintypes.HANDLE

user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD


class AlreadyInjectedError(RuntimeError):
    """Raised when the target process already owns a speedhack marker."""


def _marker_name(pid: int) -> str:
    return f"Local\\wxmini_speedhack_injected_{pid}"


def _pid_from_hwnd(hwnd: int) -> int:
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return pid.value


@dataclass
class ProcessInfo:
    pid: int
    name: str
    parent_pid: int

    def label(self) -> str:
        return f"{self.name}  (PID:{self.pid})"


def list_processes(name_filter: str = "") -> list[ProcessInfo]:
    """List running processes, optionally filtered by name substring."""

    class PROCESSENTRY32W(ctypes.Structure):
        _fields_ = [
            ("dwSize", wintypes.DWORD),
            ("cntUsage", wintypes.DWORD),
            ("th32ProcessID", wintypes.DWORD),
            ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
            ("th32ModuleID", wintypes.DWORD),
            ("cntThreads", wintypes.DWORD),
            ("th32ParentProcessID", wintypes.DWORD),
            ("pcPriClassBase", ctypes.c_long),
            ("dwFlags", wintypes.DWORD),
            ("szExeFile", ctypes.c_wchar * 260),
        ]

    kernel32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32FirstW.restype = wintypes.BOOL
    kernel32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
    kernel32.Process32NextW.restype = wintypes.BOOL

    snap = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if not snap or snap == wintypes.HANDLE(-1).value:
        return []

    result: list[ProcessInfo] = []
    pe = PROCESSENTRY32W()
    pe.dwSize = ctypes.sizeof(PROCESSENTRY32W)

    name_lower = name_filter.lower()
    if kernel32.Process32FirstW(snap, ctypes.byref(pe)):
        while True:
            name = pe.szExeFile
            if not name_filter or name_lower in name.lower():
                result.append(ProcessInfo(
                    pid=pe.th32ProcessID,
                    name=name,
                    parent_pid=pe.th32ParentProcessID,
                ))
            if not kernel32.Process32NextW(snap, ctypes.byref(pe)):
                break
    kernel32.CloseHandle(snap)
    return result


def _is_process_alive(pid: int) -> bool:
    h = kernel32.OpenProcess(0x0400, False, pid)  # PROCESS_QUERY_INFORMATION
    if not h:
        return False
    kernel32.CloseHandle(h)
    return True


def _is_process_64bit(handle: int) -> bool | None:
    """Return True if the process is 64-bit, False if 32-bit (WOW64)."""
    if platform.machine() not in ("AMD64", "x86_64"):
        return False  # 32-bit OS → all processes are 32-bit
    is_wow64 = wintypes.BOOL(False)
    try:
        if kernel32.IsWow64Process(handle, ctypes.byref(is_wow64)):
            return not is_wow64.value  # WOW64 means 32-bit
    except Exception:
        pass
    return None


def _python_is_64bit() -> bool:
    return struct.calcsize("P") * 8 == 64


# --------------------------------------------------------------------------- #
#  DLL Compilation                                                              #
# --------------------------------------------------------------------------- #

def _dll_name() -> str:
    return "speedhack_x64.dll" if _python_is_64bit() else "speedhack_x86.dll"


def _dll_path() -> Path:
    return _DLL_DIR / _dll_name()


def _find_compiler() -> tuple[str, list[str]] | None:
    """Find an available C compiler and return (compiler, build_args)."""
    # Try GCC in PATH, then well-known locations on D:
    gcc = shutil.which("gcc")
    if not gcc:
        for candidate in ("D:/mingw64/bin/gcc.exe", "D:/mingw-w64/bin/gcc.exe"):
            if os.path.isfile(candidate):
                gcc = candidate
                break
    if gcc:
        args = [
            gcc, "-shared", "-O2",
            "-nostartfiles",          # 跳过 CRT 启动代码，避免 manual map 时 FLS/TLS 初始化失败
            "-fno-stack-protector",   # 无 CRT 时无 __stack_chk_fail
            "-fno-builtin",           # 防止编译器生成隐式 memcpy/memset 调用
            "-Wl,--entry,DllMain",   # 直接以 DllMain 为入口，绕过 DllMainCRTStartup
            "-o", str(_dll_path()),
            str(_SRC_PATH),
            "-lkernel32",
            "-luser32",
        ]
        return ("gcc", args)

    # Try MSVC (cl.exe)
    cl = shutil.which("cl")
    if cl:
        args = [
            cl, "/LD", "/O2", "/nologo",
            str(_SRC_PATH),
            "/link", f"/OUT:{_dll_path()}",
            "/ENTRY:DllMain",         # 跳过 CRT 启动，直接进入 DllMain
            "kernel32.lib", "user32.lib",
        ]
        return ("cl", args)

    return None


def build_dll(force: bool = False) -> Path:
    """Return the speedhack DLL path, compiling from source if needed.

    In a PyInstaller bundle, returns the pre-compiled DLL without compiling.
    Raises ``RuntimeError`` if no DLL can be found or built.
    """
    import sys

    # In frozen (PyInstaller) mode, use the bundled pre-compiled DLL
    if getattr(sys, "frozen", False):
        for d in _get_dll_search_dirs():
            candidate = d / _dll_name()
            if candidate.exists():
                return candidate
        raise RuntimeError("打包环境中未找到预编译的 speedhack DLL")

    dll = _dll_path()
    if dll.exists() and not force:
        # The prebuilt speedhack DLL is enough for this single-file launcher;
        # do not require a C compiler or a local speedhack.c source tree.
        return dll

    compiler = _find_compiler()
    if compiler is None:
        raise RuntimeError(
            "未找到 C 编译器。请安装 MinGW (gcc) 或 Visual Studio (cl.exe) "
            "并确保其在系统 PATH 中。\n"
            "推荐: 安装 MSYS2 后运行 pacman -S mingw-w64-x86_64-gcc"
        )

    name, args = compiler
    # Ensure the compiler's bin directory is in PATH so cc1.exe can
    # find runtime DLLs like libwinpthread-1.dll.
    env = os.environ.copy()
    compiler_dir = str(Path(args[0]).resolve().parent)
    env["PATH"] = compiler_dir + os.pathsep + env.get("PATH", "")

    result = subprocess.run(
        args,
        capture_output=True,
        text=True,
        cwd=str(_DLL_DIR),
        timeout=60,
        env=env,
    )
    if result.returncode != 0:
        detail = (result.stdout + "\n" + result.stderr).strip()
        raise RuntimeError(f"编译 speedhack.dll 失败 ({name}):\n{detail}")

    if not dll.exists():
        raise RuntimeError(f"编译完成但未生成 DLL: {dll}")

    # Clean up MSVC artifacts
    for ext in (".obj", ".exp", ".lib"):
        p = _DLL_DIR / f"speedhack{ext}"
        if p.exists():
            p.unlink(missing_ok=True)

    return dll


# --------------------------------------------------------------------------- #
#  SpeedManager – DLL injection, speed control                                  #
# --------------------------------------------------------------------------- #

class SpeedManager:
    """Inject a speedhack DLL into a game process and control its speed.

    Usage::

        mgr = SpeedManager()
        mgr.inject(hwnd)        # inject into the process owning *hwnd*
        mgr.set_speed(3.0)      # 3× speed
        mgr.eject()             # clean up
    """

    def __init__(self) -> None:
        self._pid: int = 0
        self._proc_handle: int = 0
        self._alloc_addr: int = 0
        self._entry_addr: int = 0
        self._dll_path: Path | None = None
        self._speed_addr: int = 0       # remote address holding the speed double
        # Persistent injection thread (kept alive to prevent CRT cleanup)
        self._inject_thread: int = 0
        self._exit_event: int = 0       # local event handle
        self._sc_addr: int = 0          # remote shellcode address
        self._marker_event: int = 0      # named event owned by this mapping
        self._marker_name: str = ""

    @staticmethod
    def is_pid_injected(pid: int) -> bool:
        if not pid:
            return False
        try:
            handle = kernel32.OpenEventW(0x0004, False, _marker_name(pid))
        except Exception:
            return False
        if not handle:
            return False
        kernel32.CloseHandle(handle)
        return True

    def _create_marker(self, pid: int) -> None:
        name = _marker_name(pid)
        handle = kernel32.CreateEventW(None, True, False, name)
        if not handle:
            raise RuntimeError(f"无法创建注入标记 (error={ctypes.get_last_error()})")
        if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
            kernel32.CloseHandle(handle)
            raise AlreadyInjectedError(f"PID={pid} 已注入，跳过重复注入")
        self._marker_event = handle
        self._marker_name = name

    @property
    def is_injected(self) -> bool:
        if self._pid and not _is_process_alive(self._pid):
            self._cleanup()
        return self._pid != 0

    @property
    def target_pid(self) -> int:
        return self._pid

    # ----------------------------------------------------- public interface

    def inject(self, hwnd: int) -> None:
        """Build the DLL (if needed), create shared memory, and inject."""
        pid = _pid_from_hwnd(hwnd)
        if not pid:
            raise RuntimeError("无法获取目标窗口的进程 ID")
        self.inject_pid(pid)

    def inject_pid(self, pid: int) -> None:
        """Inject into a process by PID.

        The DLL analyses timing functions but does NOT patch them.
        After DllMain returns, we read the config and install hooks
        from Python using WriteProcessMemory (like Cheat Engine).
        """
        if self.is_injected:
            raise RuntimeError("已注入，请先卸载")
        if not pid:
            raise RuntimeError("PID 无效")

        if self.is_pid_injected(pid):
            raise AlreadyInjectedError(f"PID={pid} 已注入，跳过重复注入")

        proc_handle = kernel32.OpenProcess(_PROCESS_ALL_ACCESS, False, pid)
        if not proc_handle:
            err = ctypes.get_last_error()
            raise RuntimeError(f"OpenProcess 失败 (PID={pid})，错误码: {err}。请以管理员身份运行。")

        target_64 = _is_process_64bit(proc_handle)
        python_64 = _python_is_64bit()
        if target_64 is not None and target_64 != python_64:
            kernel32.CloseHandle(proc_handle)
            raise RuntimeError(
                f"架构不匹配: 目标进程 {'64' if target_64 else '32'}位，"
                f"Python {'64' if python_64 else '32'}位。"
            )

        dll = build_dll()

        # Allocate config buffer (512 bytes) in target process
        _CFG_BUF_SIZE = 512
        cfg_addr = kernel32.VirtualAllocEx(
            proc_handle, None, _CFG_BUF_SIZE,
            _MEM_COMMIT | _MEM_RESERVE, _PAGE_READWRITE,
        )
        if not cfg_addr:
            kernel32.CloseHandle(proc_handle)
            raise RuntimeError("VirtualAllocEx 失败 (config buffer)")
        # Write initial speed = 1.0
        kernel32.WriteProcessMemory(
            proc_handle, cfg_addr, struct.pack("d", 1.0), 8, None,
        )

        # Create the process-independent marker atomically before touching
        # the target. If another injector already owns it, do nothing.
        try:
            self._create_marker(pid)
        except Exception:
            kernel32.VirtualFreeEx(proc_handle, cfg_addr, 0, _MEM_RELEASE)
            kernel32.CloseHandle(proc_handle)
            raise

        # --- manual mapping (DLL analyses functions, writes config) ---
        try:
            # Manual mapping only needs immutable bytes. Avoid a shared
            # temporary file so concurrent injectors cannot race on Windows.
            temp_dll = dll
            remote_base = self._manual_map(proc_handle, dll, cfg_addr)
        except Exception as exc:
            if self._marker_event:
                kernel32.CloseHandle(self._marker_event)
                self._marker_event = 0
                self._marker_name = ""
            kernel32.VirtualFreeEx(proc_handle, cfg_addr, 0, _MEM_RELEASE)
            kernel32.CloseHandle(proc_handle)
            raise RuntimeError(f"Manual map 注入失败: {exc}")

        self._pid = pid
        self._proc_handle = proc_handle
        self._alloc_addr = remote_base
        self._speed_addr = cfg_addr
        self._dll_path = temp_dll.resolve() if temp_dll else dll.resolve()
        self._hook_patches: list[tuple[int, bytes]] = []  # (addr, saved_bytes) for unhook

        # --- Install hooks from Python using WriteProcessMemory (CE-style) ---
        hook_log: list[str] = []
        try:
            self._install_hooks_from_config(proc_handle, cfg_addr, hook_log)
        except Exception as exc:
            hook_log.append(f"hook 安装异常: {exc}")
        self._hook_log = hook_log

    def eject(self) -> None:
        """Restore hooked functions and clean up."""
        if not self.is_injected:
            return
        self.set_speed(1.0)
        time.sleep(0.1)
        # Restore original function bytes
        if hasattr(self, '_hook_patches') and self._proc_handle:
            for addr, saved in self._hook_patches:
                kernel32.WriteProcessMemory(
                    self._proc_handle, addr, saved, len(saved), None,
                )
        # Signal the exit event
        if self._exit_event:
            kernel32.SetEvent(self._exit_event)
            if self._inject_thread:
                kernel32.WaitForSingleObject(self._inject_thread, 5000)
        self._cleanup()

    def set_speed(self, speed: float) -> None:
        """Update the speed multiplier via WriteProcessMemory (real-time effect)."""
        speed = max(0.1, speed)
        if self._speed_addr and self._proc_handle:
            kernel32.WriteProcessMemory(
                self._proc_handle, self._speed_addr,
                struct.pack("d", speed), 8, None,
            )

    # ---------------------------------------------------- hook installation (CE-style)

    @staticmethod
    def _alloc_near(proc_handle: int, target: int, size: int) -> int:
        """Allocate RWX memory within ±1.8GB of target (for JMP rel32 reach)."""
        lo = max(0x10000, target - 0x70000000)
        hi = min(0x7FFFFFFEFFFF, target + 0x70000000)

        class MEMORY_BASIC_INFORMATION(ctypes.Structure):
            _fields_ = [
                ("BaseAddress", ctypes.c_void_p),
                ("AllocationBase", ctypes.c_void_p),
                ("AllocationProtect", wintypes.DWORD),
                ("RegionSize", ctypes.c_size_t),
                ("State", wintypes.DWORD),
                ("Protect", wintypes.DWORD),
                ("Type", wintypes.DWORD),
            ]

        mbi = MEMORY_BASIC_INFORMATION()
        addr = lo
        best_addr = 0
        best_dist = 1 << 63
        _MEM_FREE = 0x10000

        while addr < hi:
            ret = ctypes.windll.kernel32.VirtualQueryEx(
                proc_handle, ctypes.c_void_p(addr), ctypes.byref(mbi), ctypes.sizeof(mbi),
            )
            if ret == 0:
                break
            base = mbi.BaseAddress or 0
            region_sz = mbi.RegionSize or 0
            if region_sz == 0:
                break

            if mbi.State == _MEM_FREE and region_sz >= size + 0x10000:
                candidate = ((base + 0xFFFF) & ~0xFFFF)  # align to 64KB
                if lo <= candidate <= hi:
                    dist = abs(candidate - target)
                    if dist < best_dist:
                        best_dist = dist
                        best_addr = candidate

            addr = base + region_sz
            if addr <= base:
                break

        if best_addr:
            p = kernel32.VirtualAllocEx(
                proc_handle, ctypes.c_void_p(best_addr), size,
                _MEM_COMMIT | _MEM_RESERVE, 0x40,  # PAGE_EXECUTE_READWRITE
            )
            if p:
                return p

        # Fallback: let OS pick
        return kernel32.VirtualAllocEx(
            proc_handle, None, size,
            _MEM_COMMIT | _MEM_RESERVE, 0x40,
        )

    def _install_hooks_from_config(self, proc_handle: int, cfg_addr: int, log: list[str] | None = None) -> None:
        """Read DLL config, resolve timing functions, install hooks via WriteProcessMemory."""
        def _log(msg: str) -> None:
            if log is not None:
                log.append(msg)

        # Read config header
        buf = (ctypes.c_char * 512)()
        kernel32.ReadProcessMemory(proc_handle, cfg_addr, buf, 512, None)
        raw = bytes(buf)

        magic = struct.unpack_from('<I', raw, 8)[0]
        status = struct.unpack_from('<I', raw, 12)[0]
        _log(f"config: magic=0x{magic:08X} status={status}")
        if magic != 0x53504548 or status != 1:
            _log("DllMain 未完成配置写入，跳过 hook 安装")
            return

        # Read hook function addresses and g_realXXX pointers from config
        hook_addrs = []
        real_ptrs = []
        for i in range(6):
            hook_addrs.append(struct.unpack_from('<Q', raw, 16 + i * 8)[0])
            real_ptrs.append(struct.unpack_from('<Q', raw, 64 + i * 8)[0])
        capture_func = struct.unpack_from('<Q', raw, 112)[0]

        # Resolve timing functions from Python (same addresses in all processes)
        targets = [
            ("ntdll.dll", "RtlQueryPerformanceCounter"),
            ("kernelbase.dll", "GetTickCount"),
            ("kernelbase.dll", "GetTickCount64"),
            ("winmm.dll", "timeGetTime"),
            ("kernel32.dll", "GetSystemTimeAsFileTime"),
            ("kernel32.dll", "GetSystemTimePreciseAsFileTime"),
        ]

        resolved = []
        for dll_name, func_name in targets:
            hmod = kernel32.GetModuleHandleA(dll_name.encode())
            if not hmod:
                try:
                    hmod = kernel32.LoadLibraryA(dll_name.encode())
                except Exception:
                    pass
            addr = 0
            if hmod:
                addr = kernel32.GetProcAddress(hmod, func_name.encode()) or 0
            # Fallback to kernel32 for GetTickCount/64
            if not addr and "kernelbase" in dll_name:
                hmod2 = kernel32.GetModuleHandleA(b"kernel32.dll")
                if hmod2:
                    addr = kernel32.GetProcAddress(hmod2, func_name.encode()) or 0
            _log(f"resolve {dll_name}!{func_name}: 0x{addr:X}" if addr else f"resolve {dll_name}!{func_name}: FAILED")
            resolved.append(addr)

        # Follow JMP forwarders using ReadProcessMemory
        final_targets = []
        for i, addr in enumerate(resolved):
            final = self._follow_jmps(proc_handle, addr) if addr else 0
            if addr and final != addr:
                _log(f"  follow JMPs: 0x{addr:X} -> 0x{final:X}")
            final_targets.append(final)

        # Prepare hook entries
        entries = []
        for i in range(6):
            target = final_targets[i]
            hook = hook_addrs[i]
            real_ptr = real_ptrs[i]
            if not target or not hook or not real_ptr:
                continue
            # Read first 32 bytes of target function
            code_buf = (ctypes.c_char * 32)()
            if not kernel32.ReadProcessMemory(proc_handle, target, code_buf, 32, None):
                _log(f"  ReadProcessMemory 0x{target:X} 失败")
                continue
            code = bytes(code_buf)
            # Calculate stolen bytes (>= 5)
            stolen = self._calc_stolen(code, 5)
            if stolen <= 0:
                _log(f"  指令解码失败 at 0x{target:X}: {code[:16].hex()}")
                continue
            _log(f"  hook #{i}: target=0x{target:X} stolen={stolen} bytes={code[:stolen].hex()}")
            entries.append((target, hook, real_ptr, stolen, code[:stolen]))

        if not entries:
            _log("没有可用的 hook 入口")
            return

        # Allocate nearby page for trampolines
        tramp_page = self._alloc_near(proc_handle, entries[0][0], 4096)
        _log(f"trampoline page: 0x{tramp_page:X} (target near 0x{entries[0][0]:X}, dist={tramp_page - entries[0][0]:+d})")
        if not tramp_page:
            _log("分配 nearby 内存失败")
            return
        self._tramp_page = tramp_page
        self._hook_patches = []

        tramp_off = 0
        installed = 0
        for target, hook, real_ptr, stolen, orig in entries:
            # Build relay: FF 25 00 00 00 00 [hook_addr]  (14 bytes)
            relay_data = b'\xFF\x25\x00\x00\x00\x00' + struct.pack('<Q', hook)

            # Build original-call trampoline: stolen bytes + FF 25 00 00 00 00 [target+stolen]
            tramp_addr = tramp_page + tramp_off + 14
            fixed = self._fixup_stolen(orig, target, tramp_addr)
            jmp_back = b'\xFF\x25\x00\x00\x00\x00' + struct.pack('<Q', target + stolen)
            tramp_data = fixed + jmp_back

            full = relay_data + tramp_data
            kernel32.WriteProcessMemory(proc_handle, tramp_page + tramp_off, full, len(full), None)

            relay_addr = tramp_page + tramp_off
            orig_call = tramp_page + tramp_off + 14

            # Check rel32 reach
            rel_dist = relay_addr - (target + 5)
            if not (-0x80000000 <= rel_dist <= 0x7FFFFFFF):
                _log(f"  SKIP 0x{target:X}: relay too far (dist={rel_dist})")
                tramp_off += len(full)
                continue

            # Save original bytes for unhook
            self._hook_patches.append((target, orig))

            # Write 5-byte JMP + NOP padding at target function
            patch = b'\xE9' + struct.pack('<i', rel_dist) + b'\x90' * (stolen - 5)
            ret = kernel32.WriteProcessMemory(proc_handle, target, patch, len(patch), None)

            # Verify the write actually took effect (ACG may silently block it)
            verify_buf = (ctypes.c_char * len(patch))()
            kernel32.ReadProcessMemory(proc_handle, target, verify_buf, len(patch), None)
            actual = bytes(verify_buf)
            if actual[:5] != patch[:5]:
                _log(f"  VERIFY FAILED at 0x{target:X}: wrote {patch[:5].hex()} but read {actual[:5].hex()}")
                _log(f"  (进程可能启用了 ACG/动态代码保护，WriteProcessMemory 被拦截)")
                tramp_off += len(full)
                continue

            # Write trampoline address to g_realXXX
            kernel32.WriteProcessMemory(proc_handle, real_ptr, struct.pack('<Q', orig_call), 8, None)

            _log(f"  INSTALLED 0x{target:X} -> relay 0x{relay_addr:X} -> hook 0x{hook:X}")
            tramp_off += len(full)
            installed += 1

        _log(f"共安装 {installed}/{len(entries)} 个 hook")

        # Capture baselines by calling CaptureBaselines in target process
        if installed > 0 and capture_func:
            _log(f"调用 CaptureBaselines at 0x{capture_func:X}")
            self._call_remote_func(proc_handle, capture_func, cfg_addr)

    @staticmethod
    def _follow_jmps(proc_handle: int, addr: int) -> int:
        """Follow JMP forwarders in target process using ReadProcessMemory."""
        if not addr:
            return 0
        for _ in range(8):
            buf = (ctypes.c_char * 16)()
            if not kernel32.ReadProcessMemory(proc_handle, addr, buf, 16, None):
                break
            code = bytes(buf)
            # E9 rel32 (jmp rel32)
            if code[0] == 0xE9:
                rel = struct.unpack_from('<i', code, 1)[0]
                addr = addr + 5 + rel
                continue
            # FF 25 disp32 (jmp [rip+disp32])
            if code[0] == 0xFF and code[1] == 0x25:
                disp = struct.unpack_from('<i', code, 2)[0]
                ptr_addr = addr + 6 + disp
                ptr_buf = (ctypes.c_char * 8)()
                if not kernel32.ReadProcessMemory(proc_handle, ptr_addr, ptr_buf, 8, None):
                    break
                addr = struct.unpack('<Q', bytes(ptr_buf))[0]
                continue
            break
        return addr

    @staticmethod
    def _calc_stolen(code: bytes, min_size: int) -> int:
        """Calculate instruction boundary >= min_size using a simple x64 decoder."""
        total = 0
        while total < min_size:
            p = total
            if p >= len(code):
                return -1
            # Skip legacy prefixes
            while p < len(code) and code[p] in (0x66,0x67,0xF2,0xF3,0x2E,0x3E,0x26,0x36,0x64,0x65):
                p += 1
            if p >= len(code):
                return -1
            # REX prefix
            rw = 0
            if (code[p] & 0xF0) == 0x40:
                rw = code[p] & 8
                p += 1
            if p >= len(code):
                return -1
            op = code[p]; p += 1
            # 2-byte escape
            if op == 0x0F:
                if p >= len(code): return -1
                op2 = code[p]; p += 1
                if 0x80 <= op2 <= 0x8F:
                    total = p + 4; continue  # Jcc rel32
                # Most 0F xx have ModRM → fall through to modrm
                goto_modrm = True
            else:
                goto_modrm = False
                # 1-byte no-operand
                if (op & 0xF8) == 0x50 or op in (0x90,0xCC,0xC3,0xC9,0xCB,0xF8,0xF9,0xFC,0xFD):
                    total = p; continue
                if (op & 0xF8) == 0xB8: total = p + (8 if rw else 4); continue
                if (op & 0xF8) == 0xB0: total = p + 1; continue
                if op in (0xE8, 0xE9): total = p + 4; continue
                if op == 0xEB or (0x70 <= op <= 0x7F): total = p + 1; continue
                if op == 0xC2: total = p + 2; continue
                if op in (0x04,0x0C,0x14,0x1C,0x24,0x2C,0x34,0x3C,0xA8,0x6A,0xCD): total = p + 1; continue
                if op in (0x05,0x0D,0x15,0x1D,0x25,0x2D,0x35,0x3D,0xA9,0x68): total = p + 4; continue
                # Opcodes with ModRM
                ie = 0
                has_mr = False
                if (op & 0xC0) == 0x00 and (op & 0x07) <= 3: has_mr = True
                elif 0x84 <= op <= 0x8B: has_mr = True
                elif op in (0x8D,0x8F,0x63,0xD0,0xD1,0xD2,0xD3,0xFE,0xFF): has_mr = True
                elif op in (0xC0,0xC1): has_mr = True; ie = 1
                elif op == 0xC6: has_mr = True; ie = 1
                elif op == 0xC7: has_mr = True; ie = 4
                elif op in (0x80,0x82,0x83): has_mr = True; ie = 1
                elif op == 0x81: has_mr = True; ie = 4
                elif op == 0x69: has_mr = True; ie = 4
                elif op == 0x6B: has_mr = True; ie = 1
                elif op == 0xF6:
                    has_mr = True
                    if p < len(code) and ((code[p] >> 3) & 7) <= 1: ie = 1
                elif op == 0xF7:
                    has_mr = True
                    if p < len(code) and ((code[p] >> 3) & 7) <= 1: ie = 4
                if not has_mr:
                    return -1  # unknown instruction
                goto_modrm = True

            if goto_modrm:
                if p >= len(code): return -1
                modrm = code[p]; p += 1
                mod = modrm >> 6; rm = modrm & 7
                if mod == 3:
                    total = p + ie; continue
                sib_base = -1
                if rm == 4:
                    if p >= len(code): return -1
                    sib_base = code[p] & 7
                    p += 1  # SIB byte
                if mod == 0:
                    if rm == 5:          p += 4  # [rip+disp32]
                    elif sib_base == 5:  p += 4  # [SIB+disp32] (no base reg)
                elif mod == 1: p += 1   # disp8
                elif mod == 2: p += 4   # disp32
                total = p + ie; continue

            return -1  # shouldn't reach here
        return total

    @staticmethod
    def _call_remote_func(proc_handle: int, func_addr: int, arg: int) -> None:
        """Call a function in the remote process via CreateRemoteThread."""
        tid = wintypes.DWORD()
        ht = kernel32.CreateRemoteThread(
            proc_handle, None, 0, func_addr, arg, 0, ctypes.byref(tid),
        )
        if ht:
            kernel32.WaitForSingleObject(ht, 5000)
            kernel32.CloseHandle(ht)

    @staticmethod
    def _fixup_stolen(orig: bytes, old_addr: int, new_addr: int) -> bytes:
        """Fix RIP-relative references in stolen bytes.

        For E8/E9 (call/jmp rel32) and FF 25 (jmp [rip+disp32]),
        adjust the 4-byte displacement by (old_addr - new_addr).
        """
        data = bytearray(orig)
        delta = old_addr - new_addr
        i = 0
        while i < len(data):
            b = data[i]
            # Skip REX prefix
            off = i
            if (b & 0xF0) == 0x40:
                i += 1
                if i >= len(data):
                    break
                b = data[i]

            # E8 call rel32 / E9 jmp rel32
            if b in (0xE8, 0xE9) and i + 4 < len(data):
                rel = struct.unpack_from('<i', data, i + 1)[0]
                struct.pack_into('<i', data, i + 1, rel + delta)
                i += 5
                continue

            # FF 25: jmp [rip+disp32]
            if b == 0xFF and i + 1 < len(data) and data[i + 1] == 0x25:
                if i + 5 < len(data):
                    disp = struct.unpack_from('<i', data, i + 2)[0]
                    struct.pack_into('<i', data, i + 2, disp + delta)
                i += 6
                continue

            # For other instructions, advance by 1 (simplified; most prologues
            # don't have RIP-relative refs in the first 5-8 bytes)
            i = off + 1

        return bytes(data)

    # ---------------------------------------------------- internal helpers

    @staticmethod
    def _read_dll_log() -> str:
        """Read the speedhack DLL diagnostic log for debugging."""
        import tempfile as _tmpmod
        candidates = [
            Path(__file__).with_name("speedhack.log"),
            Path(_tmpmod.gettempdir()) / "speedhack.log",
        ]
        for log_path in candidates:
            try:
                if log_path.exists():
                    text = log_path.read_text(encoding="utf-8", errors="replace").strip()
                    if text:
                        return text
            except OSError:
                pass
        return ""

    def _find_remote_module(self) -> int:
        """Return the remote HMODULE of our injected DLL, or 0."""
        if not self._dll_path:
            return 0
        dll_name_lower = self._dll_path.name.lower()
        try:
            snap = kernel32.CreateToolhelp32Snapshot(0x00000008, self._pid)  # TH32CS_SNAPMODULE
            if not snap or snap == wintypes.HANDLE(-1).value:
                return 0

            class MODULEENTRY32W(ctypes.Structure):
                _fields_ = [
                    ("dwSize", wintypes.DWORD),
                    ("th32ModuleID", wintypes.DWORD),
                    ("th32ProcessID", wintypes.DWORD),
                    ("GlblcntUsage", wintypes.DWORD),
                    ("ProccntUsage", wintypes.DWORD),
                    ("modBaseAddr", ctypes.c_void_p),
                    ("modBaseSize", wintypes.DWORD),
                    ("hModule", ctypes.c_void_p),
                    ("szModule", ctypes.c_wchar * 256),
                    ("szExePath", ctypes.c_wchar * 260),
                ]

            me = MODULEENTRY32W()
            me.dwSize = ctypes.sizeof(MODULEENTRY32W)

            kernel32.Module32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
            kernel32.Module32FirstW.restype = wintypes.BOOL
            kernel32.Module32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(MODULEENTRY32W)]
            kernel32.Module32NextW.restype = wintypes.BOOL

            found = 0
            if kernel32.Module32FirstW(snap, ctypes.byref(me)):
                while True:
                    if me.szModule.lower() == dll_name_lower:
                        found = me.hModule or 0
                        break
                    if not kernel32.Module32NextW(snap, ctypes.byref(me)):
                        break
            kernel32.CloseHandle(snap)
            return found
        except Exception:
            return 0

    # ------------------------------------------------- manual mapping

    def _manual_map(self, proc_handle: int, dll_path: Path, speed_addr: int = 0) -> int:
        """Manual-map a DLL into the target process, bypassing LoadLibrary.

        Returns the remote base address on success.
        Raises RuntimeError on failure.
        """
        dll_data = bytearray(dll_path.read_bytes())

        # ---- parse PE ----
        if dll_data[0:2] != b'MZ':
            raise RuntimeError("Invalid PE: bad DOS signature")
        e_lfanew = struct.unpack_from('<I', dll_data, 0x3C)[0]
        if struct.unpack_from('<I', dll_data, e_lfanew)[0] != 0x4550:
            raise RuntimeError("Invalid PE: bad NT signature")

        fh_off = e_lfanew + 4
        oh_off = fh_off + 20
        num_sections = struct.unpack_from('<H', dll_data, fh_off + 2)[0]
        opt_hdr_size = struct.unpack_from('<H', dll_data, fh_off + 16)[0]

        magic = struct.unpack_from('<H', dll_data, oh_off)[0]
        if magic != 0x020B:
            raise RuntimeError(f"Only PE32+ (x64) is supported (got 0x{magic:04X})")

        entry_rva    = struct.unpack_from('<I', dll_data, oh_off + 16)[0]
        image_base   = struct.unpack_from('<Q', dll_data, oh_off + 24)[0]
        size_of_image = struct.unpack_from('<I', dll_data, oh_off + 56)[0]
        size_of_hdrs = struct.unpack_from('<I', dll_data, oh_off + 60)[0]

        dd_off = oh_off + 112  # DataDirectory[0]
        import_rva,  import_sz  = struct.unpack_from('<II', dll_data, dd_off + 1 * 8)
        reloc_rva,   reloc_sz   = struct.unpack_from('<II', dll_data, dd_off + 5 * 8)

        # sections
        sec_off = oh_off + opt_hdr_size
        sections = []
        for i in range(num_sections):
            o = sec_off + i * 40
            vsize    = struct.unpack_from('<I', dll_data, o + 8)[0]
            vaddr    = struct.unpack_from('<I', dll_data, o + 12)[0]
            raw_size = struct.unpack_from('<I', dll_data, o + 16)[0]
            raw_ptr  = struct.unpack_from('<I', dll_data, o + 20)[0]
            sections.append((vaddr, vsize, raw_ptr, raw_size))

        # RVA-to-file-offset converter (RVA != file offset for sections)
        def r2o(rva: int) -> int:
            for va, vs, rp, rs in sections:
                if va <= rva < va + max(vs, rs):
                    return rva - va + rp
            return rva  # headers area

        # ---- allocate remote memory ----
        remote_base = kernel32.VirtualAllocEx(
            proc_handle, None, size_of_image,
            _MEM_COMMIT | _MEM_RESERVE, 0x40,  # PAGE_EXECUTE_READWRITE
        )
        if not remote_base:
            raise RuntimeError(f"VirtualAllocEx 失败 (需要 {size_of_image} 字节)")

        written = ctypes.c_size_t(0)

        # ---- copy headers ----
        kernel32.WriteProcessMemory(
            proc_handle, remote_base,
            bytes(dll_data[:size_of_hdrs]), size_of_hdrs, ctypes.byref(written),
        )

        # ---- copy sections ----
        for vaddr, vsize, raw_ptr, raw_size in sections:
            if raw_size == 0:
                continue
            kernel32.WriteProcessMemory(
                proc_handle, remote_base + vaddr,
                bytes(dll_data[raw_ptr:raw_ptr + raw_size]),
                raw_size, ctypes.byref(written),
            )

        # ---- base relocations ----
        delta = remote_base - image_base
        if delta != 0 and reloc_rva and reloc_sz:
            self._mm_relocations(proc_handle, remote_base, dll_data, r2o, reloc_rva, reloc_sz, delta)

        # ---- resolve imports ----
        if import_rva and import_sz:
            self._mm_imports(proc_handle, remote_base, dll_data, r2o, import_rva)

        # ---- call entry point (CRT init + DllMain) ----
        self._entry_addr = remote_base + entry_rva if entry_rva else 0
        if entry_rva:
            ok = self._mm_call_entry(proc_handle, remote_base, remote_base + entry_rva, speed_addr)
            if not ok:
                kernel32.VirtualFreeEx(proc_handle, remote_base, 0, _MEM_RELEASE)
                raise RuntimeError("DllMain 返回 FALSE 或执行超时")

        return remote_base

    @staticmethod
    def _mm_relocations(proc_handle, remote_base, dll_data, r2o, reloc_rva, reloc_sz, delta):
        off = r2o(reloc_rva)
        end = off + reloc_sz
        while off < end:
            page_rva, block_sz = struct.unpack_from('<II', dll_data, off)
            if block_sz < 8:
                break
            n_entries = (block_sz - 8) // 2
            for i in range(n_entries):
                entry = struct.unpack_from('<H', dll_data, off + 8 + i * 2)[0]
                rtype = entry >> 12
                r_off = entry & 0xFFF
                addr = remote_base + page_rva + r_off
                if rtype == 10:  # IMAGE_REL_BASED_DIR64
                    buf = ctypes.c_uint64(0)
                    kernel32.ReadProcessMemory(proc_handle, addr, ctypes.byref(buf), 8, None)
                    buf.value += delta
                    kernel32.WriteProcessMemory(proc_handle, addr, ctypes.byref(buf), 8, None)
                elif rtype == 3:  # IMAGE_REL_BASED_HIGHLOW
                    buf = ctypes.c_uint32(0)
                    kernel32.ReadProcessMemory(proc_handle, addr, ctypes.byref(buf), 4, None)
                    buf.value = (buf.value + delta) & 0xFFFFFFFF
                    kernel32.WriteProcessMemory(proc_handle, addr, ctypes.byref(buf), 4, None)
                # type 0 = padding, skip
            off += block_sz

    @staticmethod
    def _mm_imports(proc_handle, remote_base, dll_data, r2o, import_rva):
        off = r2o(import_rva)
        written = ctypes.c_size_t(0)
        while True:
            olt_rva, _ts, _fwd, name_rva, ft_rva = struct.unpack_from('<IIIII', dll_data, off)
            if name_rva == 0:
                break

            # DLL name
            name_off = r2o(name_rva)
            nend = dll_data.index(b'\x00', name_off)
            dll_name = bytes(dll_data[name_off:nend])

            # Resolve locally (system DLLs have same base in all processes)
            hmod = kernel32.GetModuleHandleA(dll_name)
            if not hmod:
                hmod = kernel32.LoadLibraryA(dll_name)
            if not hmod:
                off += 20
                continue

            thunk_rva = olt_rva if olt_rva else ft_rva
            thunk_off = r2o(thunk_rva)
            iat_rva = ft_rva
            idx = 0
            while True:
                t_off = thunk_off + idx * 8
                if t_off + 8 > len(dll_data):
                    break
                thunk_val = struct.unpack_from('<Q', dll_data, t_off)[0]
                if thunk_val == 0:
                    break

                func_addr = 0
                if thunk_val & (1 << 63):  # ordinal
                    ordinal = thunk_val & 0xFFFF
                    func_addr = kernel32.GetProcAddress(hmod, ordinal)
                else:
                    hn_rva = thunk_val & 0x7FFFFFFF
                    hn_off = r2o(hn_rva)
                    fn_start = hn_off + 2
                    fn_end = dll_data.index(b'\x00', fn_start)
                    func_name = bytes(dll_data[fn_start:fn_end])
                    func_addr = kernel32.GetProcAddress(hmod, func_name)

                if func_addr:
                    dest = remote_base + iat_rva + idx * 8
                    kernel32.WriteProcessMemory(
                        proc_handle, dest,
                        struct.pack('<Q', func_addr), 8, ctypes.byref(written),
                    )
                idx += 1
            off += 20

    def _mm_call_entry(self, proc_handle, remote_base, entry_addr, speed_addr=0) -> bool:
        """Build shellcode that calls DllMain(ATTACH), waits on an event,
        then calls DllMain(DETACH) when signalled.

        The speed_addr is passed as lpReserved (r8) to DllMain so the DLL
        can read/write the speed value directly from process memory.
        """
        # Create an event for signalling eject
        local_event = kernel32.CreateEventW(None, True, False, None)
        if not local_event:
            return False

        # Duplicate the event handle into the target process
        remote_event = wintypes.HANDLE()
        if not kernel32.DuplicateHandle(
            kernel32.GetCurrentProcess(), local_event,
            proc_handle, ctypes.byref(remote_event),
            0, False, 2,  # DUPLICATE_SAME_ACCESS
        ):
            kernel32.CloseHandle(local_event)
            return False

        # Resolve WaitForSingleObject address (same in all processes)
        hk32 = kernel32.GetModuleHandleW("kernel32.dll")
        wait_addr = kernel32.GetProcAddress(hk32, b"WaitForSingleObject")
        if not wait_addr:
            kernel32.CloseHandle(local_event)
            return False

        ev = remote_event.value
        if not isinstance(ev, int):
            ev = ev.value if hasattr(ev, 'value') else int(ev)

        # -- build shellcode --
        sc = bytearray()
        sc += b'\x48\x83\xEC\x28'                                  # sub rsp, 0x28
        # DllMain(hModule, DLL_PROCESS_ATTACH, speed_addr)
        sc += b'\x48\xB9' + struct.pack('<Q', remote_base)         # mov rcx, hModule
        sc += b'\xBA\x01\x00\x00\x00'                              # mov edx, 1
        sc += b'\x49\xB8' + struct.pack('<Q', speed_addr)          # mov r8, speed_addr
        sc += b'\x48\xB8' + struct.pack('<Q', entry_addr)          # mov rax, entry
        sc += b'\xFF\xD0'                                           # call rax
        sc += b'\x85\xC0'                                           # test eax, eax
        # jz .fail  (offset filled below)
        jz_pos = len(sc)
        sc += b'\x74\x00'                                           # placeholder

        # WaitForSingleObject(exit_event, INFINITE)
        sc += b'\x48\xB9' + struct.pack('<Q', ev)                   # mov rcx, event
        sc += b'\x48\xC7\xC2\xFF\xFF\xFF\xFF'                      # mov rdx, -1
        sc += b'\x48\xB8' + struct.pack('<Q', wait_addr)            # mov rax, WaitForSingleObject
        sc += b'\xFF\xD0'                                           # call rax
        # DllMain(hModule, DLL_PROCESS_DETACH, NULL)
        sc += b'\x48\xB9' + struct.pack('<Q', remote_base)         # mov rcx, hModule
        sc += b'\x31\xD2'                                           # xor edx, edx
        sc += b'\x4D\x31\xC0'                                      # xor r8, r8
        sc += b'\x48\xB8' + struct.pack('<Q', entry_addr)          # mov rax, entry
        sc += b'\xFF\xD0'                                           # call rax
        sc += b'\xB8\x01\x00\x00\x00'                              # mov eax, 1
        sc += b'\x48\x83\xC4\x28'                                  # add rsp, 0x28
        sc += b'\xC3'                                               # ret
        # .fail:
        fail_pos = len(sc)
        sc += b'\x31\xC0'                                           # xor eax, eax
        sc += b'\x48\x83\xC4\x28'                                  # add rsp, 0x28
        sc += b'\xC3'                                               # ret

        # patch jz offset
        sc[jz_pos + 1] = fail_pos - (jz_pos + 2)

        # -- inject & run --
        sc_addr = kernel32.VirtualAllocEx(
            proc_handle, None, len(sc),
            _MEM_COMMIT | _MEM_RESERVE, 0x40,
        )
        if not sc_addr:
            kernel32.CloseHandle(local_event)
            return False

        written = ctypes.c_size_t(0)
        kernel32.WriteProcessMemory(proc_handle, sc_addr, bytes(sc), len(sc),
                                    ctypes.byref(written))

        tid = wintypes.DWORD()
        ht = kernel32.CreateRemoteThread(proc_handle, None, 0, sc_addr,
                                         None, 0, ctypes.byref(tid))
        if not ht:
            kernel32.VirtualFreeEx(proc_handle, sc_addr, 0, _MEM_RELEASE)
            kernel32.CloseHandle(local_event)
            return False

        # Poll the config header instead of sleeping for a fixed interval.
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline:
            cfg_buf = (ctypes.c_ubyte * 16)()
            if kernel32.ReadProcessMemory(proc_handle, speed_addr, cfg_buf, 16, None):
                raw = bytes(cfg_buf)
                if (struct.unpack_from('<I', raw, 8)[0] == 0x53504548 and
                        struct.unpack_from('<I', raw, 12)[0] == 1):
                    break
            time.sleep(0.02)

        # Check: if thread is still running → ATTACH succeeded, waiting on event
        rc = kernel32.WaitForSingleObject(ht, 0)
        if rc == 0:  # WAIT_OBJECT_0 → thread already exited
            ec = wintypes.DWORD()
            kernel32.GetExitCodeThread(ht, ctypes.byref(ec))
            kernel32.CloseHandle(ht)
            kernel32.VirtualFreeEx(proc_handle, sc_addr, 0, _MEM_RELEASE)
            kernel32.CloseHandle(local_event)
            return ec.value != 0

        # Thread is alive – store handles for eject()
        self._inject_thread = ht
        self._exit_event = local_event
        self._sc_addr = sc_addr
        return True

    def _cleanup(self) -> None:
        # Close persistent thread resources
        if self._marker_event:
            kernel32.CloseHandle(self._marker_event)
            self._marker_event = 0
            self._marker_name = ""
        if self._inject_thread:
            kernel32.CloseHandle(self._inject_thread)
            self._inject_thread = 0
        if self._exit_event:
            kernel32.CloseHandle(self._exit_event)
            self._exit_event = 0
        if self._sc_addr and self._proc_handle:
            kernel32.VirtualFreeEx(self._proc_handle, self._sc_addr, 0, _MEM_RELEASE)
            self._sc_addr = 0
        # Free speed buffer
        if self._speed_addr and self._proc_handle:
            kernel32.VirtualFreeEx(self._proc_handle, self._speed_addr, 0, _MEM_RELEASE)
            self._speed_addr = 0
        # Free DLL image
        if self._alloc_addr and self._proc_handle:
            kernel32.VirtualFreeEx(self._proc_handle, self._alloc_addr, 0, _MEM_RELEASE)
        if self._proc_handle:
            kernel32.CloseHandle(self._proc_handle)
        self._pid = 0
        self._proc_handle = 0
        self._alloc_addr = 0
        self._entry_addr = 0
        self._dll_path = None

    def __del__(self) -> None:
        try:
            if self.is_injected:
                self.eject()
        except Exception:
            pass
