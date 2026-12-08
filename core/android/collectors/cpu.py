import re
from typing import Optional


def parse_proc_stat(raw: str) -> tuple[dict, dict[int, int]]:
    """
    Parse /proc/stat into:
      - aggregate dict {"total": int, "idle": int}
      - per-core dict {core_id: total_ticks}
    """
    agg = {"total": 0, "idle": 0}
    cores: dict[int, int] = {}

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if line.startswith("cpu "):
            try:
                parts = [int(x) for x in line.split()[1:9]]
                if len(parts) >= 5:
                    agg = {"total": sum(parts), "idle": parts[3] + parts[4]}
            except (ValueError, IndexError):
                pass
            continue

        m = re.match(r"^cpu(\d+)\s+", line)
        if m:
            try:
                core_id = int(m.group(1))
                parts = [int(x) for x in line.split()[1:9]]
                if parts:
                    cores[core_id] = sum(parts)
            except (ValueError, IndexError):
                pass

    return agg, cores


def parse_pid_stat_line(line: str) -> Optional[tuple[int, str, int]]:
    """
    Safely parse a /proc/<pid>/stat or /proc/<pid>/task/<tid>/stat line.
    Uses find('(') and rfind(')') so thread names with spaces or parentheses
    never shift subsequent numeric fields.
    Returns (tid, comm, utime + stime) or None.
    """
    line = line.strip()
    if not line:
        return None
    lp = line.find("(")
    rp = line.rfind(")")
    if lp < 0 or rp <= lp:
        return None
    try:
        tid = int(line[:lp].strip())
        comm = line[lp + 1 : rp]
        rest = line[rp + 1 :].split()
        # rest[0] is field 3 (state); field 14 is utime -> rest[11], field 15 is stime -> rest[12]
        if len(rest) < 13:
            return None
        ticks = int(rest[11]) + int(rest[12])
        return tid, comm, ticks
    except (ValueError, IndexError):
        return None


def parse_cpufreq(raw: str) -> tuple[float, float, float]:
    """
    Parse cpufreq policy lines: '<policy_path> <cur_khz> <max_khz>'.
    Picks the cluster with the highest max_khz (big/prime cores).
    Returns (cur_mhz, max_mhz, freq_pct), or (-1.0, -1.0, -1.0) if unavailable.
    """
    best_cur_khz = -1
    best_max_khz = -1

    for line in raw.splitlines():
        parts = line.strip().split()
        if len(parts) < 3:
            continue
        try:
            cur_khz = int(parts[-2])
            max_khz = int(parts[-1])
        except ValueError:
            continue
        if cur_khz <= 0 or max_khz <= 0:
            continue
        if max_khz > best_max_khz:
            best_max_khz = max_khz
            best_cur_khz = cur_khz

    if best_max_khz <= 0 or best_cur_khz <= 0:
        return -1.0, -1.0, -1.0

    cur_mhz = round(best_cur_khz / 1000.0, 1)
    max_mhz = round(best_max_khz / 1000.0, 1)
    pct = round(min(100.0, best_cur_khz / best_max_khz * 100.0), 1)
    return cur_mhz, max_mhz, pct


def classify_thread(tid: int, pid: int, comm: str) -> Optional[str]:
    """
    Classify engine/app threads for bottleneck attribution.
    Returns 'main_engine', 'render', 'main_pid', or None.
    """
    low = comm.lower()
    if low.startswith(("unitymain", "gamethread", "mainthread", "glthread")):
        return "main_engine"
    if low.startswith(("unitygfxdevice", "renderthread", "rhithread")):
        return "render"
    if tid == pid:
        return "main_pid"
    return None


class CPUCollector:
    """
    Reads /proc/stat (system & per-core), /proc/<pid>/stat,
    /proc/<pid>/task/*/stat (per-thread single-core %), and big-core cpufreq
    in ONE batched adb shell call. No root required.
    """

    def __init__(self, adb, pid: int):
        self.adb = adb
        self.pid = pid
        self._prev_sys: Optional[dict] = None
        self._prev_cores: dict[int, int] = {}
        self._prev_proc: Optional[int] = None
        self._prev_threads: dict[int, int] = {}

    def collect(self) -> dict:
        cmd = (
            f'cat /proc/stat 2>/dev/null; '
            f'echo "===PROC==="; cat /proc/{self.pid}/stat 2>/dev/null; '
            f'echo "===THREADS==="; cat /proc/{self.pid}/task/*/stat 2>/dev/null; '
            f'echo "===CPUFREQ==="; '
            f'if ls -d /sys/devices/system/cpu/cpufreq/policy* >/dev/null 2>&1; then '
            f'for p in /sys/devices/system/cpu/cpufreq/policy*; do '
            f'[ -d "$p" ] && echo "$p $(cat "$p/scaling_cur_freq" 2>/dev/null) '
            f'$(cat "$p/cpuinfo_max_freq" 2>/dev/null)"; done; '
            f'else '
            f'for p in /sys/devices/system/cpu/cpu[0-9]*/cpufreq; do '
            f'[ -d "$p" ] && echo "$p $(cat "$p/scaling_cur_freq" 2>/dev/null) '
            f'$(cat "$p/cpuinfo_max_freq" 2>/dev/null)"; done; '
            f'fi'
        )
        raw = self.adb.shell(cmd, timeout=6)

        sys_raw, rest = self._split_section(raw, "===PROC===")
        proc_raw, rest = self._split_section(rest, "===THREADS===")
        threads_raw, freq_raw = self._split_section(rest, "===CPUFREQ===")

        sys_data, cur_cores = parse_proc_stat(sys_raw)
        proc_parsed = parse_pid_stat_line(proc_raw)
        proc_ticks = proc_parsed[2] if proc_parsed is not None else None

        cur_threads: dict[int, tuple[str, int]] = {}
        for line in threads_raw.splitlines():
            parsed = parse_pid_stat_line(line)
            if parsed is not None:
                tid, comm, ticks = parsed
                cur_threads[tid] = (comm, ticks)

        big_cur_mhz, big_max_mhz, big_freq_pct = parse_cpufreq(freq_raw)

        result: dict = {
            "cpu_app": 0.0,
            "cpu_system": 0.0,
            "cpu_top_thread_pct": -1.0,
            "cpu_top_thread_name": "",
            "cpu_main_pct": -1.0,
            "cpu_main_name": "",
            "cpu_render_pct": -1.0,
            "cpu_render_name": "",
            "cpu_big_freq_mhz": big_cur_mhz,
            "cpu_big_max_mhz": big_max_mhz,
            "cpu_big_freq_pct": big_freq_pct,
        }

        if self._prev_sys is not None and sys_data["total"] > self._prev_sys["total"]:
            d_total = sys_data["total"] - self._prev_sys["total"]
            d_idle = sys_data["idle"] - self._prev_sys["idle"]

            result["cpu_system"] = round(
                min(100.0, max(0.0, (1.0 - d_idle / d_total) * 100.0)), 1
            )
            if proc_ticks is not None and self._prev_proc is not None:
                d_proc = max(0, proc_ticks - self._prev_proc)
                result["cpu_app"] = round(min(100.0, (d_proc / d_total) * 100.0), 1)

            # Hotplug-safe single-core denominator
            core_dts = [
                cur_cores[c] - self._prev_cores[c]
                for c in cur_cores
                if c in self._prev_cores and cur_cores[c] > self._prev_cores[c]
            ]
            per_core_ticks = (
                (sum(core_dts) / len(core_dts))
                if core_dts
                else (d_total / max(1, len(cur_cores)))
            )

            if per_core_ticks > 0 and self._prev_threads:
                top_pct = -1.0
                top_name = ""
                best_engine: Optional[tuple[float, str]] = None
                best_pid: Optional[tuple[float, str]] = None
                best_render: Optional[tuple[float, str]] = None

                for tid, (comm, ticks) in cur_threads.items():
                    prev_t = self._prev_threads.get(tid)
                    if prev_t is None:
                        continue
                    dt = max(0, ticks - prev_t)
                    pct = round(min(100.0, (dt / per_core_ticks) * 100.0), 1)

                    if pct > top_pct:
                        top_pct = pct
                        top_name = comm

                    role = classify_thread(tid, self.pid, comm)
                    if role == "main_engine":
                        if best_engine is None or pct > best_engine[0]:
                            best_engine = (pct, comm)
                    elif role == "render":
                        if best_render is None or pct > best_render[0]:
                            best_render = (pct, comm)
                    elif role == "main_pid":
                        if best_pid is None or pct > best_pid[0]:
                            best_pid = (pct, comm)

                if top_pct >= 0:
                    result["cpu_top_thread_pct"] = top_pct
                    result["cpu_top_thread_name"] = top_name

                chosen_main = best_engine if best_engine is not None else best_pid
                if chosen_main is not None:
                    result["cpu_main_pct"] = chosen_main[0]
                    result["cpu_main_name"] = chosen_main[1]

                if best_render is not None:
                    result["cpu_render_pct"] = best_render[0]
                    result["cpu_render_name"] = best_render[1]

        self._prev_sys = sys_data
        self._prev_cores = cur_cores
        self._prev_proc = proc_ticks
        self._prev_threads = {tid: ticks for tid, (_comm, ticks) in cur_threads.items()}
        return result

    @staticmethod
    def _split_section(text: str, marker: str) -> tuple[str, str]:
        idx = text.find(marker)
        if idx < 0:
            return text, ""
        return text[:idx], text[idx + len(marker) :]
