import subprocess
import sys
from dataclasses import dataclass

_SUBPROCESS_KWARGS = (
    {"creationflags": subprocess.CREATE_NO_WINDOW}
    if sys.platform == "win32"
    else {}
)


@dataclass
class AndroidDevice:
    serial: str
    model: str
    android_version: str

    def __str__(self):
        return f"{self.model}  [{self.serial}]"


def list_android_devices() -> list[AndroidDevice]:
    try:
        result = subprocess.run(
            ["adb", "devices", "-l"],
            capture_output=True, text=True,
            encoding="utf-8", errors="replace",
            timeout=5,
            **_SUBPROCESS_KWARGS,
        )
    except FileNotFoundError:
        raise RuntimeError(
            "adb not found.\n"
            "Please install Android SDK Platform Tools and add it to PATH.\n"
            "Download: https://developer.android.com/studio/releases/platform-tools"
        )
    except subprocess.TimeoutExpired:
        return []

    devices = []
    for line in result.stdout.splitlines()[1:]:
        line = line.strip()
        if not line or "offline" in line or "unauthorized" in line:
            continue
        if "device" not in line:
            continue

        serial = line.split()[0]
        try:
            model = subprocess.run(
                ["adb", "-s", serial, "shell", "getprop", "ro.product.model"],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=3,
                **_SUBPROCESS_KWARGS,
            ).stdout.strip()

            android_ver = subprocess.run(
                ["adb", "-s", serial, "shell", "getprop", "ro.build.version.release"],
                capture_output=True, text=True,
                encoding="utf-8", errors="replace",
                timeout=3,
                **_SUBPROCESS_KWARGS,
            ).stdout.strip()

            devices.append(AndroidDevice(serial, model or serial, android_ver))
        except Exception:
            devices.append(AndroidDevice(serial, serial, "Unknown"))

    return devices
