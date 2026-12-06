from __future__ import annotations

import argparse
import concurrent.futures
import datetime as dt
import json
import msvcrt
import os
import sys
import time
from pathlib import Path

import psutil

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from upstream_speed_manager import AlreadyInjectedError, SpeedManager

DEBUG = Path(os.environ.get("WXMINI_DEBUG_DIR", str(ROOT / "debug")))
LOG = DEBUG / "accelerate.log"
STATUS_JSON = DEBUG / "manual_status.json"
STATUS_TEXT = DEBUG / "manual_status.txt"
CONTROL = DEBUG / "manual_control.json"


def log(message: str) -> None:
    DEBUG.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with LOG.open("a", encoding="utf-8") as stream:
        stream.write(f"{stamp} {message}\n")


def write_json_atomic(path: Path, payload: dict) -> None:
    DEBUG.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + ".tmp")
    temporary.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, path)


def read_command(last_seq: int) -> tuple[int, str, float]:
    try:
        payload = json.loads(CONTROL.read_text(encoding="utf-8-sig"))
        try:
            os.remove(CONTROL)
        except OSError:
            pass
        seq = int(payload.get("seq", 0))
        if seq == last_seq:
            return last_seq, "", 1.0
        return seq, str(payload.get("action", "")), float(payload.get("speed", 10.0))
    except FileNotFoundError:
        return last_seq, "", 1.0
    except Exception as exc:
        log(f"COMMAND READ error={exc}")
        return last_seq, "", 1.0


def renderer_pids() -> list[int]:
    result: list[int] = []
    for process in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if (process.info.get("name") or "").lower() != "wechatappex.exe":
                continue
            command_line = " ".join(process.info.get("cmdline") or [])
            if "--type=renderer" in command_line:
                result.append(int(process.info["pid"]))
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            continue
    return sorted(set(result))


def inject(pid: int, speed: float) -> tuple[int, SpeedManager | None, str]:
    if SpeedManager.is_pid_injected(pid):
        log(f"SKIP PID={pid} marker already present")
        return pid, None, "already injected"
    manager = SpeedManager()
    try:
        manager.inject_pid(pid)
        manager.set_speed(speed)
        hooks = len(getattr(manager, "_hook_patches", []))
        return pid, manager, f"{hooks} hooks"
    except Exception as exc:
        try:
            manager.eject()
        except Exception:
            pass
        if isinstance(exc, AlreadyInjectedError):
            log(f"SKIP PID={pid} injection race")
            return pid, None, "already injected"
        return pid, None, str(exc)


def eject(pid: int, manager: SpeedManager) -> None:
    try:
        manager.eject()
        log(f"EJECT PID={pid}")
    except Exception as exc:
        log(f"EJECT PID={pid} error={exc}")


def inject_missing(pids: list[int], managers: dict[int, SpeedManager], speed: float) -> str:
    missing = [pid for pid in pids if pid not in managers]
    if not missing:
        return ""
    last_error = ""
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, len(missing))) as pool:
        outcomes = list(pool.map(lambda pid: inject(pid, speed), missing))
    for pid, manager, detail in outcomes:
        if manager is not None:
            managers[pid] = manager
            log(f"OK PID={pid} {detail}")
        elif detail != "already injected":
            last_error = f"PID {pid}: {detail}"
            log(f"FAIL PID={pid} {detail}")
    return last_error


def write_status(state: str, speed: float, active: bool, injected: list[int], detected: list[int], message: str, event: str, error: str = "") -> None:
    write_json_atomic(STATUS_JSON, {
        "state": state,
        "speed": speed,
        "active": active,
        "injected": injected,
        "detected": detected,
        "message": message,
        "last_event": event,
        "error": error,
        "python_pid": os.getpid(),
        "updated": dt.datetime.now().isoformat(timespec="seconds"),
    })
    fields = [
        state,
        "1" if active else "0",
        f"{speed:g}",
        str(len(injected)),
        str(len(detected)),
        message.replace("\t", " ").replace("\r", " ").replace("\n", " "),
        error.replace("\t", " ").replace("\r", " ").replace("\n", " "),
        event.replace("\t", " ").replace("\r", " ").replace("\n", " "),
    ]
    STATUS_TEXT.write_text("\t".join(fields), encoding="utf-8")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="WeChat mini-program manual speed control")
    parser.add_argument("--speed", type=float, default=10.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    default_speed = max(1.1, min(args.speed, 50.0))
    DEBUG.mkdir(parents=True, exist_ok=True)
    lock_stream = (DEBUG / "speed_core.lock").open("a+b")
    try:
        lock_stream.seek(0)
        msvcrt.locking(lock_stream.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError:
        log("DUPLICATE helper refused: another speed_core is already running")
        lock_stream.close()
        time.sleep(2.0)
        return 9

    managers: dict[int, SpeedManager] = {}
    active = False
    speed = 1.0
    last_seq = 0
    last_error = ""
    log(f"ENGINE START pid={os.getpid()} default_speed={default_speed:g}")

    try:
        while True:
            seq, action, requested_speed = read_command(last_seq)
            event = ""
            if action:
                last_seq = seq
                event = action
                log(f"COMMAND seq={seq} action={action} speed={requested_speed:g}")
                if action == "start":
                    active = True
                    speed = max(1.1, min(requested_speed, 50.0))
                elif action == "stop":
                    active = False
                    speed = 1.0
                elif action == "shutdown":
                    break

            detected = renderer_pids()
            live = set(detected)
            for pid in list(managers):
                if pid not in live:
                    eject(pid, managers.pop(pid))

            target_speed = speed if active else 1.0
            fixed = inject_missing(detected, managers, target_speed)
            if fixed:
                last_error = fixed
            for pid, manager in list(managers.items()):
                try:
                    manager.set_speed(target_speed)
                except Exception as exc:
                    last_error = f"PID {pid}: {exc}"

            injected = sorted(managers)
            if active:
                state = "running"
                message = f"加速中：{len(injected)}/{len(detected)} 个 renderer，{speed:g} 倍"
            else:
                state = "paused"
                message = f"已暂停：{len(injected)}/{len(detected)} 个 renderer 保持注入，当前 1 倍"
            write_status(state, speed, active, injected, detected, message, event, last_error)
            time.sleep(0.25)
    except KeyboardInterrupt:
        log("ENGINE interrupted")
    finally:
        for pid, manager in list(managers.items()):
            eject(pid, manager)
        write_status("stopped", 1.0, False, [], renderer_pids(), "已退出，计时器已恢复", "shutdown")
        log("ENGINE STOP restored")
        try:
            lock_stream.seek(0)
            msvcrt.locking(lock_stream.fileno(), msvcrt.LK_UNLCK, 1)
        except Exception:
            pass
        lock_stream.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
