from typing import Optional


class CPUCollector:
    """
    Reads /proc/stat (system) and /proc/<pid>/stat (process) twice
    and computes CPU% from the delta. No root required.
    """

    def __init__(self, adb, pid: int):
        self.adb = adb
        self.pid = pid
        self._prev_sys: Optional[dict] = None
        self._prev_proc: Optional[int] = None

    def collect(self) -> dict:
        sys_raw  = self.adb.shell("cat /proc/stat | head -1")
        proc_raw = self.adb.shell(f"cat /proc/{self.pid}/stat")

        sys_data   = self._parse_sys(sys_raw)
        proc_ticks = self._parse_proc(proc_raw)

        result = {"cpu_app": 0.0, "cpu_system": 0.0}

        if self._prev_sys is not None and proc_ticks is not None:
            d_total = sys_data["total"] - self._prev_sys["total"]
            d_idle  = sys_data["idle"]  - self._prev_sys["idle"]
            d_proc  = proc_ticks - (self._prev_proc or 0)

            if d_total > 0:
                result["cpu_system"] = round((1.0 - d_idle / d_total) * 100.0, 1)
                result["cpu_app"]    = round((d_proc  / d_total) * 100.0, 1)

        self._prev_sys  = sys_data
        self._prev_proc = proc_ticks
        return result

    # ------------------------------------------------------------------ #

    @staticmethod
    def _parse_sys(raw: str) -> dict:
        try:
            # cpu  user nice system idle iowait irq softirq steal ...
            parts  = [int(x) for x in raw.split()[1:9]]
            idle   = parts[3] + parts[4]   # idle + iowait
            return {"total": sum(parts), "idle": idle}
        except Exception:
            return {"total": 0, "idle": 0}

    @staticmethod
    def _parse_proc(raw: str) -> Optional[int]:
        try:
            parts = raw.split()
            return int(parts[13]) + int(parts[14])  # utime + stime
        except Exception:
            return None
