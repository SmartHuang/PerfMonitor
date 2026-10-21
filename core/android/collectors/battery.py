import re
from typing import Optional


_CURRENT_PATHS = [
    "/sys/class/power_supply/battery/current_now",
    "/sys/class/power_supply/Battery/current_now",
    "/sys/class/power_supply/bms/current_now",
]


class BatteryCollector:
    def __init__(self, adb):
        self.adb = adb
        self._current_path: Optional[str] = self._probe_current()

    def _probe_current(self) -> Optional[str]:
        for path in _CURRENT_PATHS:
            out = self.adb.shell(f"cat {path} 2>/dev/null")
            if out and "No such" not in out and "Permission" not in out:
                return path
        return None

    def collect(self) -> dict:
        raw = self.adb.shell("dumpsys battery")
        result: dict = {
            "battery_level":      0,
            "battery_temp":       0.0,
            "battery_voltage_mv": 0,
            "battery_current_ma": None,
        }

        m = re.search(r"^\s*level:\s*(\d+)", raw, re.MULTILINE)
        if m:
            result["battery_level"] = int(m.group(1))

        m = re.search(r"^\s*temperature:\s*(\d+)", raw, re.MULTILINE)
        if m:
            result["battery_temp"] = int(m.group(1)) / 10.0   # 0.1 °C → °C

        # 限定行首，避免误匹配“Max charging voltage”。
        m = re.search(r"^\s*voltage:\s*(\d+)", raw, re.MULTILINE)
        if m:
            result["battery_voltage_mv"] = int(m.group(1))

        if self._current_path:
            cur = self.adb.shell(f"cat {self._current_path} 2>/dev/null")
            try:
                result["battery_current_ma"] = abs(int(cur)) / 1000.0
            except (ValueError, TypeError):
                pass

        return result
