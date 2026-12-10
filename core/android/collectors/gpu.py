from pathlib import Path
import re
from typing import Optional

# Ordered static usage candidates: (mode, path)
# modes:
#   "pct"          - percentage (or permille > 100) as first number
#   "ratio"        - "<busy> <total>" counters (Adreno kgsl gpubusy)
#   "devfreq_load" - "<load>@<freq_hz>"
_STATIC_USAGE_CANDIDATES: list[tuple[str, str]] = [
    # Qualcomm Adreno
    ("pct", "/sys/class/kgsl/kgsl-3d0/gpu_busy_percentage"),
    ("ratio", "/sys/class/kgsl/kgsl-3d0/gpubusy"),
    ("pct", "/sys/class/kgsl/kgsl-3d0/devfreq/gpu_load"),
    # MediaTek GED
    ("pct", "/sys/module/ged/parameters/gpu_loading"),
    ("pct", "/sys/kernel/ged/hal/gpu_utilization"),
    ("pct", "/sys/kernel/debug/ged/hal/gpu_utilization"),
    # Generic / Samsung / Kirin / Mali
    ("pct", "/sys/kernel/gpu/gpu_busy"),
    ("pct", "/sys/class/misc/mali0/device/utilization"),
    ("pct", "/sys/bus/platform/drivers/mali/gpu_utilization"),
    ("pct", "/sys/devices/platform/mali/utilization"),
    ("pct", "/sys/class/devfreq/gpufreq/gpu_scene_aware/utilisation"),
    ("devfreq_load", "/sys/class/devfreq/gpufreq/load"),
    ("pct", "/proc/mali/utilization"),
]

# Dynamic usage globs evaluated in the same single probe script: (mode, glob_expr)
_DYNAMIC_USAGE_GLOBS: list[tuple[str, str]] = [
    ("devfreq_load", "/sys/class/devfreq/*gpu*/load"),
    ("devfreq_load", "/sys/class/devfreq/*mali*/load"),
    ("devfreq_load", "/sys/class/devfreq/*kgsl*/load"),
    ("pct", "/sys/devices/platform/*mali*/utilization"),
    ("pct", "/sys/devices/platform/*gpu*/utilization"),
    ("pct", "/sys/devices/platform/*mali*/gpu_busy"),
    ("pct", "/sys/devices/platform/*gpu*/gpu_busy"),
]

# Ordered static frequency pairs: (cur_path, max_path_or_empty)
_STATIC_FREQ_PAIRS: list[tuple[str, str]] = [
    ("/sys/class/kgsl/kgsl-3d0/gpuclk", "/sys/class/kgsl/kgsl-3d0/max_gpuclk"),
    ("/sys/class/kgsl/kgsl-3d0/devfreq/cur_freq", "/sys/class/kgsl/kgsl-3d0/devfreq/max_freq"),
    ("/sys/class/kgsl/kgsl-3d0/clock_mhz", "/sys/class/kgsl/kgsl-3d0/max_gpuclk"),
    ("/sys/kernel/gpu/gpu_clock", "/sys/kernel/gpu/gpu_max_clock"),
    ("/sys/class/devfreq/gpufreq/cur_freq", "/sys/class/devfreq/gpufreq/max_freq"),
    ("/proc/gpufreq/gpufreq_opp_freq", ""),
]

_DYNAMIC_FREQ_GLOBS: list[str] = [
    "/sys/class/devfreq/*gpu*/cur_freq",
    "/sys/class/devfreq/*mali*/cur_freq",
    "/sys/class/devfreq/*kgsl*/cur_freq",
]

_ERROR_MARKERS = ("no such", "permission", "denied", "not found", "inaccessible")
_REMOTE_KGSL_BIN = "/data/local/tmp/pm_kgsl_gpu"
_REPO_ROOT = Path(__file__).resolve().parents[3]

# Conservative nominal peak clocks (non-Plus SKUs) used only when sysfs
# max_gpuclk is blocked by SELinux; runtime frequencies higher than this
# automatically raise `_max_freq_mhz`.
_ADRENO_NOMINAL_MAX_MHZ: dict[str, float] = {
    "Adreno418": 600.0,
    "Adreno430": 600.0,
    "Adreno512": 647.0,
    "Adreno530": 624.0,
    "Adreno540": 710.0,
    "Adreno610": 600.0,
    "Adreno618": 700.0,
    "Adreno619": 825.0,
    "Adreno620": 625.0,
    "Adreno630": 710.0,
    "Adreno640": 585.0,
    "Adreno642": 490.0,
    "Adreno650": 587.0,
    "Adreno660": 840.0,
    "Adreno730": 818.0,
    "Adreno740": 680.0,
    "Adreno750": 903.0,
}


def lookup_nominal_max_mhz(gpu_name: str) -> float:
    """Return conservative nominal peak MHz for common Adreno GPUs, or -1.0 if unknown."""
    if not gpu_name:
        return -1.0
    key = gpu_name.strip()
    if key in _ADRENO_NOMINAL_MAX_MHZ:
        return _ADRENO_NOMINAL_MAX_MHZ[key]
    compact = re.sub(r"\s+", "", key)
    return _ADRENO_NOMINAL_MAX_MHZ.get(compact, -1.0)


def _looks_like_error(raw: str) -> bool:
    if not raw or not raw.strip():
        return True
    low = raw.lower()
    return any(m in low for m in _ERROR_MARKERS)


def parse_gpu_usage(raw: str, mode: str = "pct") -> float:
    """
    Parse raw GPU utilization output according to `mode`.
    Returns percentage in [0.0, 100.0], or -1.0 if unparseable / error.
    """
    if _looks_like_error(raw):
        return -1.0

    text = raw.strip()
    if mode == "ratio":
        nums = re.findall(r"\d+(?:\.\d+)?", text)
        if len(nums) < 2:
            return -1.0
        busy = float(nums[0])
        total = float(nums[1])
        if total <= 0:
            return 0.0
        pct = busy / total * 100.0
        return round(min(100.0, max(0.0, pct)), 1)

    if mode == "devfreq_load":
        head = text.split("@", 1)[0] if "@" in text else text
        m = re.search(r"(\d+(?:\.\d+)?)", head)
        if not m:
            return -1.0
        val = float(m.group(1))
        if val > 100.0:
            val /= 10.0
        return round(min(100.0, max(0.0, val)), 1)

    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return -1.0
    val = float(m.group(1))
    if val > 100.0:  # some drivers expose permille (0–1000)
        val /= 10.0
    return round(min(100.0, max(0.0, val)), 1)


def parse_freq_mhz(raw: str) -> float:
    """
    Parse GPU frequency string (Hz, kHz, MHz, or 'load@hz') into MHz.
    Returns -1.0 if missing / invalid / non-positive.
    """
    if _looks_like_error(raw):
        return -1.0

    text = raw.strip()
    if "@" in text:
        text = text.split("@", 1)[1]

    m = re.search(r"(\d+(?:\.\d+)?)", text)
    if not m:
        return -1.0
    val = float(m.group(1))
    if val <= 0:
        return -1.0

    if val > 1_000_000:
        val /= 1_000_000.0
    elif val > 10_000:
        val /= 1_000.0
    return round(val, 1)


def parse_kgsl_helper_output(raw: str) -> Optional[dict]:
    """
    Parse one-line output from `pm_kgsl_gpu --once`:
      KGSL_OK chip_id=0x4010800 gpu=Adreno418 elapsed_ms=250.40 usage=85.6 active_mhz=180.0 max_mhz=180.0 freq_pct=100.0
    Returns parsed metrics dict or None on KGSL_ERR / malformed output.
    """
    if not raw:
        return None
    for line in raw.splitlines():
        line = line.strip()
        if not line.startswith("KGSL_OK"):
            continue
        kv: dict[str, str] = {}
        for tok in line.split()[1:]:
            if "=" in tok:
                k, v = tok.split("=", 1)
                kv[k] = v
        try:
            usage = float(kv["usage"])
            active_mhz = float(kv["active_mhz"])
            max_mhz = float(kv["max_mhz"])
            freq_pct = float(kv["freq_pct"])
        except (KeyError, ValueError):
            return None
        return {
            "gpu_usage": round(min(100.0, max(0.0, usage)), 1),
            "gpu_freq_mhz": round(active_mhz, 1) if active_mhz >= 0 else -1.0,
            "gpu_max_mhz": round(max_mhz, 1) if max_mhz > 0 else -1.0,
            "gpu_freq_pct": round(min(100.0, max(0.0, freq_pct)), 1) if freq_pct >= 0 else -1.0,
            "gpu_name": kv.get("gpu", "Adreno"),
        }
    return None


def _short_source_name(path: str) -> str:
    parts = [p for p in path.split("/") if p]
    if len(parts) >= 2:
        if parts[-2] == "kgsl-3d0":
            return f"kgsl/{parts[-1]}"
        if parts[-2] == "parameters":
            return f"{parts[-3]}/{parts[-1]}" if len(parts) >= 3 else parts[-1]
        return f"{parts[-2]}/{parts[-1]}"
    return parts[-1] if parts else path


class GPUCollector:
    """
    Reads vendor-specific sysfs/procfs nodes for GPU utilization and frequency,
    falling back to rootless `/dev/kgsl-3d0` hardware perfcounter ioctls on
    Adreno devices whose sysfs nodes are blocked by SELinux.
    """

    def __init__(self, adb):
        self.adb = adb
        self._probed = False
        self._usage_path: Optional[str] = None
        self._usage_mode: str = "pct"
        self._freq_cur_path: Optional[str] = None
        self._max_freq_mhz: float = -1.0
        self._use_kgsl_helper = False
        self._kgsl_gpu_name = "Adreno"

    @property
    def source(self) -> str:
        if self._usage_path:
            return _short_source_name(self._usage_path)
        if self._use_kgsl_helper:
            return f"kgsl-ioctl ({self._kgsl_gpu_name})"
        if self._freq_cur_path:
            return "freq-only"
        return "unavailable"

    def _build_probe_script(self) -> str:
        lines: list[str] = [
            '_rd() { v=$(head -n 1 "$1" 2>/dev/null | tr -d "\\r\\n"); [ -n "$v" ] && printf "%s\\n" "$v"; }'
        ]
        for mode, path in _STATIC_USAGE_CANDIDATES:
            lines.append(
                f'if [ -r "{path}" ]; then v=$(_rd "{path}"); [ -n "$v" ] && echo "U|{mode}|{path}|$v"; fi'
            )
        for mode, glob_expr in _DYNAMIC_USAGE_GLOBS:
            lines.append(
                f'for p in {glob_expr}; do [ -r "$p" ] || continue; v=$(_rd "$p"); [ -n "$v" ] && echo "U|{mode}|$p|$v"; done'
            )
        seen_max: set[str] = set()
        for cur_p, max_p in _STATIC_FREQ_PAIRS:
            lines.append(
                f'if [ -r "{cur_p}" ]; then v=$(_rd "{cur_p}"); [ -n "$v" ] && echo "FC|{cur_p}|$v"; fi'
            )
            if max_p and max_p not in seen_max:
                seen_max.add(max_p)
                lines.append(
                    f'if [ -r "{max_p}" ]; then v=$(_rd "{max_p}"); [ -n "$v" ] && echo "FM|{max_p}|$v"; fi'
                )
        for glob_expr in _DYNAMIC_FREQ_GLOBS:
            lines.append(
                f'for p in {glob_expr}; do [ -r "$p" ] || continue; v=$(_rd "$p"); [ -n "$v" ] && echo "FC|$p|$v"; '
                f'mp="${{p%cur_freq}}max_freq"; if [ -r "$mp" ]; then mv=$(_rd "$mp"); [ -n "$mv" ] && echo "FM|$mp|$mv"; fi; done'
            )
        lines.append(
            'if [ -r /dev/kgsl-3d0 ]; then echo "DEV|kgsl|$(getprop ro.product.cpu.abi 2>/dev/null | tr -d "\\r\\n")"; fi'
        )
        return "; ".join(lines)

    @staticmethod
    def _resolve_kgsl_binary(abi: str) -> Optional[Path]:
        norm = abi.strip().lower()
        if "arm64" in norm or "aarch64" in norm:
            abi_dir = "arm64-v8a"
        elif norm.startswith("armeabi"):
            abi_dir = "armeabi-v7a"
        else:
            return None
        candidate = _REPO_ROOT / "bin" / "android" / abi_dir / "pm_kgsl_gpu"
        return candidate if candidate.is_file() else None

    def _setup_kgsl_helper(self, abi: str) -> bool:
        local_bin = self._resolve_kgsl_binary(abi)
        if local_bin is None:
            return False

        local_size = local_bin.stat().st_size
        remote_wc = self.adb.shell(f"wc -c {_REMOTE_KGSL_BIN} 2>/dev/null")
        remote_size = -1
        if remote_wc:
            m = re.match(r"(\d+)", remote_wc.strip())
            if m:
                remote_size = int(m.group(1))

        if remote_size != local_size:
            if not self.adb.push(str(local_bin), _REMOTE_KGSL_BIN):
                return False
            self.adb.shell(f"chmod 755 {_REMOTE_KGSL_BIN}")

        test_out = self.adb.shell(f"{_REMOTE_KGSL_BIN} --once 200", timeout=5)
        parsed = parse_kgsl_helper_output(test_out)
        if parsed is None:
            return False

        self._use_kgsl_helper = True
        self._kgsl_gpu_name = parsed["gpu_name"]
        if parsed["gpu_max_mhz"] > 0:
            self._max_freq_mhz = parsed["gpu_max_mhz"]
        elif self._max_freq_mhz <= 0:
            nominal = lookup_nominal_max_mhz(parsed["gpu_name"])
            if nominal > 0:
                self._max_freq_mhz = nominal
        return True

    def _probe(self):
        self._probed = True
        out = self.adb.shell(self._build_probe_script(), timeout=6)
        if not out:
            return

        max_map: dict[str, float] = {}
        freq_cands: list[tuple[str, float]] = []
        usage_cands: list[tuple[str, str, str]] = []
        kgsl_abi: Optional[str] = None

        for raw_line in out.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            parts = line.split("|")
            kind = parts[0]
            if kind == "U" and len(parts) >= 4:
                mode, path, val = parts[1], parts[2], "|".join(parts[3:])
                usage_cands.append((mode, path, val))
            elif kind == "FC" and len(parts) >= 3:
                path, val = parts[1], "|".join(parts[2:])
                mhz = parse_freq_mhz(val)
                if mhz > 0:
                    freq_cands.append((path, mhz))
            elif kind == "FM" and len(parts) >= 3:
                path, val = parts[1], "|".join(parts[2:])
                mhz = parse_freq_mhz(val)
                if mhz > 0:
                    max_map[path] = mhz
            elif kind == "DEV" and len(parts) >= 3 and parts[1] == "kgsl":
                kgsl_abi = parts[2]

        # Choose first valid usage node (static priority preserved by probe order)
        devfreq_freq_fallback: Optional[tuple[str, float]] = None
        for mode, path, val in usage_cands:
            if parse_gpu_usage(val, mode) >= 0:
                if self._usage_path is None:
                    self._usage_path = path
                    self._usage_mode = mode
                if mode == "devfreq_load" and devfreq_freq_fallback is None:
                    mhz = parse_freq_mhz(val)
                    if mhz > 0:
                        devfreq_freq_fallback = (path, mhz)

        # Choose frequency cur/max pair preserving static priority
        if freq_cands:
            pair_map = dict(_STATIC_FREQ_PAIRS)
            chosen_path, chosen_mhz = freq_cands[0]
            self._freq_cur_path = chosen_path
            sibling_max = pair_map.get(chosen_path, "")
            if not sibling_max and chosen_path.endswith("cur_freq"):
                sibling_max = chosen_path[: -len("cur_freq")] + "max_freq"
            self._max_freq_mhz = max_map.get(sibling_max, -1.0)
            if self._max_freq_mhz > 0 and chosen_mhz > self._max_freq_mhz:
                self._max_freq_mhz = chosen_mhz
        elif devfreq_freq_fallback is not None:
            self._freq_cur_path, _chosen_mhz = devfreq_freq_fallback
            self._max_freq_mhz = -1.0

        # Fallback to rootless /dev/kgsl-3d0 ioctl helper if sysfs usage is inaccessible
        if self._usage_path is None and kgsl_abi:
            self._setup_kgsl_helper(kgsl_abi)

    def collect(self) -> dict:
        if not self._probed:
            self._probe()

        if self._use_kgsl_helper:
            raw = self.adb.shell(f"{_REMOTE_KGSL_BIN} --once 250", timeout=5)
            parsed = parse_kgsl_helper_output(raw)
            if parsed is None:
                return {
                    "gpu_usage": -1.0,
                    "gpu_freq_mhz": -1.0,
                    "gpu_max_mhz": round(self._max_freq_mhz, 1) if self._max_freq_mhz > 0 else -1.0,
                    "gpu_freq_pct": -1.0,
                }
            cur_mhz = parsed["gpu_freq_mhz"]
            helper_max = parsed["gpu_max_mhz"]
            if helper_max > 0 and helper_max > self._max_freq_mhz:
                self._max_freq_mhz = helper_max
            elif self._max_freq_mhz <= 0:
                nominal = lookup_nominal_max_mhz(parsed["gpu_name"])
                if nominal > 0:
                    self._max_freq_mhz = nominal
            if self._max_freq_mhz > 0 and cur_mhz > self._max_freq_mhz:
                self._max_freq_mhz = cur_mhz
            freq_pct = -1.0
            if cur_mhz > 0 and self._max_freq_mhz > 0:
                freq_pct = round(min(100.0, cur_mhz / self._max_freq_mhz * 100.0), 1)
            return {
                "gpu_usage": parsed["gpu_usage"],
                "gpu_freq_mhz": cur_mhz,
                "gpu_max_mhz": round(self._max_freq_mhz, 1) if self._max_freq_mhz > 0 else -1.0,
                "gpu_freq_pct": freq_pct,
            }

        if not self._usage_path and not self._freq_cur_path:
            return {
                "gpu_usage": -1.0,
                "gpu_freq_mhz": -1.0,
                "gpu_max_mhz": -1.0,
                "gpu_freq_pct": -1.0,
            }

        cmds: list[str] = []
        if self._usage_path:
            cmds.append(
                f'echo "U=$(head -n 1 "{self._usage_path}" 2>/dev/null | tr -d "\\r\\n")"'
            )
        if self._freq_cur_path and self._freq_cur_path != self._usage_path:
            cmds.append(
                f'echo "FC=$(head -n 1 "{self._freq_cur_path}" 2>/dev/null | tr -d "\\r\\n")"'
            )

        raw = self.adb.shell("; ".join(cmds), timeout=5)
        u_raw = ""
        fc_raw = ""
        for line in raw.splitlines():
            if line.startswith("U="):
                u_raw = line[2:]
            elif line.startswith("FC="):
                fc_raw = line[3:]

        if self._freq_cur_path and self._freq_cur_path == self._usage_path:
            fc_raw = u_raw

        usage = parse_gpu_usage(u_raw, self._usage_mode) if self._usage_path else -1.0
        cur_mhz = parse_freq_mhz(fc_raw) if self._freq_cur_path else -1.0

        if self._max_freq_mhz > 0 and cur_mhz > self._max_freq_mhz:
            self._max_freq_mhz = cur_mhz

        freq_pct = -1.0
        if cur_mhz > 0 and self._max_freq_mhz > 0:
            freq_pct = round(min(100.0, cur_mhz / self._max_freq_mhz * 100.0), 1)

        return {
            "gpu_usage": usage,
            "gpu_freq_mhz": cur_mhz,
            "gpu_max_mhz": round(self._max_freq_mhz, 1) if self._max_freq_mhz > 0 else -1.0,
            "gpu_freq_pct": freq_pct,
        }
