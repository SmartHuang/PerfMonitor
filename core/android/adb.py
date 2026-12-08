import subprocess
import sys
from typing import Optional

_SUBPROCESS_KWARGS = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32"
    else {}
)


class ADB:
    def __init__(self, serial: str):
        self.serial = serial
        self._base = ["adb", "-s", serial]

    def shell(self, cmd: str, timeout: int = 5) -> str:
        try:
            result = subprocess.run(
                self._base + ["shell", cmd],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=timeout,
                **_SUBPROCESS_KWARGS,
            )
            return result.stdout.strip()
        except subprocess.TimeoutExpired:
            return ""
        except Exception:
            return ""

    def push(self, local_path: str, remote_path: str, timeout: int = 15) -> bool:
        try:
            result = subprocess.run(
                self._base + ["push", local_path, remote_path],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=timeout,
                **_SUBPROCESS_KWARGS,
            )
            return result.returncode == 0
        except Exception:
            return False

    def get_pid(self, package: str) -> Optional[int]:
        out = self.shell(f"pidof {package}")
        if out:
            try:
                return int(out.split()[0])
            except (ValueError, IndexError):
                pass
        # fallback: ps
        out = self.shell(f"ps -A | grep {package}", timeout=8)
        for line in out.splitlines():
            parts = line.split()
            if len(parts) >= 2 and package == parts[-1]:
                try:
                    return int(parts[1])
                except (ValueError, IndexError):
                    pass
        return None

    def list_running_apps(self) -> list[str]:
        out = self.shell("ps -A", timeout=10)
        packages: set[str] = set()
        _skip_prefixes = (
            "com.android.", "android.", "com.google.android.gms",
            "com.sec.android.", "com.qualcomm.", "com.mediatek.",
            "com.samsung.", "org.chromium.", "system", "root",
        )
        for line in out.splitlines():
            parts = line.split()
            if not parts:
                continue
            name = parts[-1]
            if name.count(".") < 1 or "/" in name or ":" in name:
                continue
            if any(name.startswith(p) for p in _skip_prefixes):
                continue
            packages.add(name)
        return sorted(packages)

    def get_top_app(self) -> Optional[str]:
        out = self.shell(
            "dumpsys activity activities | grep mResumedActivity"
        )
        if out:
            for part in out.split():
                if "/" in part and "." in part.split("/")[0]:
                    return part.split("/")[0]
        # Newer Android: try focus
        out2 = self.shell(
            "dumpsys activity activities | grep 'ResumedActivity'"
        )
        if out2:
            for part in out2.split():
                if "/" in part and "." in part.split("/")[0]:
                    return part.split("/")[0]
        return None
