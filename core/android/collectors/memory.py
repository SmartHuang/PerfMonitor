import re


class MemoryCollector:
    """
    Parses 'dumpsys meminfo <package>' for PSS breakdown. No root required.
    All values are in KB.
    """

    def __init__(self, adb, package: str):
        self.adb = adb
        self.package = package

    def collect(self) -> dict:
        raw = self.adb.shell(f"dumpsys meminfo {self.package}", timeout=6)

        result = {
            "mem_pss_kb":      0,
            "mem_java_kb":     0,
            "mem_native_kb":   0,
            "mem_graphics_kb": 0,
            "mem_stack_kb":    0,
        }

        _patterns = {
            "mem_pss_kb":      r"TOTAL PSS:\s+(\d+)",
            "mem_java_kb":     r"Java Heap:\s+(\d+)",
            "mem_native_kb":   r"Native Heap:\s+(\d+)",
            "mem_graphics_kb": r"Graphics:\s+(\d+)",
            "mem_stack_kb":    r"Stack:\s+(\d+)",
        }

        for key, pattern in _patterns.items():
            m = re.search(pattern, raw)
            if m:
                result[key] = int(m.group(1))

        # Older Android fallback
        if result["mem_pss_kb"] == 0:
            m = re.search(r"TOTAL\s+(\d+)", raw)
            if m:
                result["mem_pss_kb"] = int(m.group(1))

        return result
