import re
from typing import Optional


def _empty_meminfo() -> dict:
    return {
        "mem_pss_kb":      0,
        "mem_java_kb":     0,
        "mem_native_kb":   0,
        "mem_graphics_kb": 0,
        "mem_stack_kb":    0,
    }


def parse_meminfo(raw: str) -> dict:
    """Parse `dumpsys meminfo` text output into a KB breakdown dict."""
    result = _empty_meminfo()
    if not raw:
        return result

    patterns = {
        "mem_pss_kb":      r"TOTAL PSS:\s+(\d+)",
        "mem_java_kb":     r"Java Heap:\s+(\d+)",
        "mem_native_kb":   r"Native Heap:\s+(\d+)",
        "mem_graphics_kb": r"Graphics:\s+(\d+)",
        "mem_stack_kb":    r"Stack:\s+(\d+)",
    }

    for key, pattern in patterns.items():
        m = re.search(pattern, raw)
        if m:
            result[key] = int(m.group(1))

    # Older Android fallback
    if result["mem_pss_kb"] == 0:
        m = re.search(r"TOTAL\s+(\d+)", raw)
        if m:
            result["mem_pss_kb"] = int(m.group(1))

    return result


class MemoryCollector:
    """
    Parses 'dumpsys meminfo' for PSS breakdown without root.
    Prefers `--local` flags so system_server skips the Binder IPC into the
    target app process that triggers ART Explicit concurrent copying GC.
    Falls back to throttled remote sampling (every 5 ticks) on older devices.
    All values are in KB.
    """

    def __init__(self, adb, package: str):
        self.adb = adb
        self.package = package
        self._mode: str = "local_summary"
        self._probed: bool = False
        self._remote_tick: int = 0
        self._remote_interval: int = 5
        self._cached: Optional[dict] = None

    @property
    def source(self) -> str:
        if self._mode in ("local_summary", "local"):
            return "meminfo-local"
        return f"meminfo-remote({self._remote_interval}s)"

    def _probe(self) -> dict:
        probes = (
            ("local_summary", f"dumpsys meminfo -s --local {self.package}"),
            ("local", f"dumpsys meminfo --local {self.package}"),
            ("remote_throttled", f"dumpsys meminfo {self.package}"),
        )
        for mode, cmd in probes:
            raw = self.adb.shell(cmd, timeout=6)
            if "no process found" in raw.lower():
                return _empty_meminfo()
            parsed = parse_meminfo(raw)
            if parsed["mem_pss_kb"] > 0:
                self._mode = mode
                self._probed = True
                self._cached = dict(parsed)
                if mode == "remote_throttled":
                    self._remote_tick = 1
                return parsed
        return _empty_meminfo()

    def collect(self) -> dict:
        if not self._probed:
            return self._probe()

        if self._mode == "local_summary":
            raw = self.adb.shell(
                f"dumpsys meminfo -s --local {self.package}", timeout=6
            )
            return parse_meminfo(raw)

        if self._mode == "local":
            raw = self.adb.shell(
                f"dumpsys meminfo --local {self.package}", timeout=6
            )
            return parse_meminfo(raw)

        if self._cached is not None and (self._remote_tick % self._remote_interval != 0):
            self._remote_tick += 1
            return dict(self._cached)

        raw = self.adb.shell(f"dumpsys meminfo {self.package}", timeout=6)
        parsed = parse_meminfo(raw)
        if parsed["mem_pss_kb"] > 0:
            self._cached = dict(parsed)
        self._remote_tick += 1
        return parsed
