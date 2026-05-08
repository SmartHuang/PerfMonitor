import re
from typing import Optional

# Probe these paths in order; first readable one wins.
_CANDIDATE_PATHS = [
    # Qualcomm Adreno
    "/sys/class/kgsl/kgsl-3d0/gpu_busy_percentage",
    "/sys/class/kgsl/kgsl-3d0/devfreq/gpu_load",
    # ARM Mali
    "/sys/class/misc/mali0/device/utilization",
    "/sys/kernel/gpu/gpu_busy",
    "/sys/bus/platform/drivers/mali/gpu_utilization",
    # MediaTek
    "/sys/kernel/debug/ged/hal/gpu_utilization",
    "/proc/mali/utilization",
]


class GPUCollector:
    """
    Reads vendor-specific sysfs/procfs nodes for GPU utilisation.
    Returns gpu_usage=-1 if the device path is inaccessible (no root /
    vendor doesn't expose it).
    """

    def __init__(self, adb):
        self.adb = adb
        self._path: Optional[str] = None
        self._probed = False

    def _probe(self):
        self._probed = True
        for path in _CANDIDATE_PATHS:
            out = self.adb.shell(f"cat {path} 2>/dev/null")
            if out and "No such" not in out and "Permission" not in out:
                self._path = path
                return

    def collect(self) -> dict:
        if not self._probed:
            self._probe()

        if not self._path:
            return {"gpu_usage": -1}

        raw = self.adb.shell(f"cat {self._path} 2>/dev/null")
        if not raw:
            return {"gpu_usage": -1}

        m = re.search(r"(\d+(?:\.\d+)?)", raw)
        if not m:
            return {"gpu_usage": -1}

        val = float(m.group(1))
        if val > 100:       # some paths return permille (0–1000)
            val /= 10.0
        return {"gpu_usage": round(val, 1)}
