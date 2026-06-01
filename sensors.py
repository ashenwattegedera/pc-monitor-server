"""
sensors.py — collects hardware metrics from:
  1. LibreHardwareMonitor (http://localhost:8085/data.json)
     → CPU, GPU (AMD/NVIDIA/Intel fallback), motherboard
  2. pynvml (NVIDIA only, optional override)
  3. psutil (RAM + disk)
"""

import time
import asyncio
import httpx
import psutil
from typing import Optional, Any

try:
    import pynvml
    pynvml.nvmlInit()
    NVML_AVAILABLE = True
    print("[sensors] pynvml initialized OK")
except Exception as e:
    NVML_AVAILABLE = False
    print(f"[sensors] pynvml unavailable: {e}")

from models import SystemSnapshot, GPUMetrics, CPUMetrics, RAMMetrics, DiskMetrics

LHM_URL = "http://localhost:8085/data.json"

_prev_disk_io: dict = {}
_prev_disk_time: float = 0.0


# ----------------------------
# LHM SENSOR HELPERS
# ----------------------------

def _parse_float(value: Any) -> Optional[float]:
    try:
        return float(str(value).replace(",", ".").split()[0])
    except Exception:
        return None


def _find_all_sensors(node: dict, hardware_keywords: list[str], sensor_keywords: list[str]):
    """
    Flexible recursive search across LHM tree.
    Works for AMD / NVIDIA / Intel because it does NOT assume structure.
    """
    results = []

    text = node.get("Text", "")
    children = node.get("Children", [])

    hw_match = any(k.lower() in text.lower() for k in hardware_keywords)

    if hw_match:
        for child in children:
            child_text = child.get("Text", "")

            for sk in sensor_keywords:
                if sk.lower() in child_text.lower():
                    val = _parse_float(child.get("Value"))
                    if val is not None:
                        results.append((child_text, val))

    for c in children:
        results.extend(_find_all_sensors(c, hardware_keywords, sensor_keywords))

    return results


async def fetch_lhm() -> Optional[dict]:
    try:
        async with httpx.AsyncClient(timeout=2.0) as client:
            r = await client.get(LHM_URL)
            r.raise_for_status()
            return r.json()
    except Exception:
        return None


# ----------------------------
# NVML (NVIDIA ONLY)
# ----------------------------

def read_nvml_gpu() -> dict:
    if not NVML_AVAILABLE:
        return {}

    try:
        handle = pynvml.nvmlDeviceGetHandleByIndex(0)

        name = pynvml.nvmlDeviceGetName(handle)
        if isinstance(name, bytes):
            name = name.decode("utf-8")

        mem = pynvml.nvmlDeviceGetMemoryInfo(handle)
        util = pynvml.nvmlDeviceGetUtilizationRates(handle)

        return {
            "name": name,
            "vram_used_mb": mem.used / 1024 / 1024,
            "vram_total_mb": mem.total / 1024 / 1024,
            "power_draw_w": pynvml.nvmlDeviceGetPowerUsage(handle) / 1000.0,
            "power_limit_w": pynvml.nvmlDeviceGetEnforcedPowerLimit(handle) / 1000.0,
            "core_load": float(util.gpu),
            "core_clock_mhz": float(pynvml.nvmlDeviceGetClockInfo(handle, pynvml.NVML_CLOCK_GRAPHICS)),
            "vram_clock_mhz": float(pynvml.nvmlDeviceGetClockInfo(handle, pynvml.NVML_CLOCK_MEM)),
        }

    except Exception as e:
        print(f"[sensors] NVML error: {e}")
        return {}


# ----------------------------
# PSUTIL (RAM + DISK)
# ----------------------------

def read_psutil():
    global _prev_disk_io, _prev_disk_time

    vm = psutil.virtual_memory()

    ram = RAMMetrics(
        used_mb=vm.used / 1024 / 1024,
        total_mb=vm.total / 1024 / 1024,
        load_pct=vm.percent,
    )

    now = time.time()

    try:
        io = psutil.disk_io_counters(perdisk=True)
    except Exception:
        io = {}

    elapsed = now - _prev_disk_time if _prev_disk_time else 1.0
    disks = []

    for part in psutil.disk_partitions(all=False):
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except PermissionError:
            continue

        disk_key = part.device.replace("\\", "").replace(":", "")

        read_rate = None
        write_rate = None

        if disk_key in io and disk_key in _prev_disk_io and elapsed > 0:
            curr = io[disk_key]
            prev = _prev_disk_io[disk_key]

            read_rate = (curr.read_bytes - prev.read_bytes) / elapsed / 1024 / 1024
            write_rate = (curr.write_bytes - prev.write_bytes) / elapsed / 1024 / 1024

        if disk_key in io:
            _prev_disk_io[disk_key] = io[disk_key]

        disks.append(DiskMetrics(
            name=part.device,
            used_gb=usage.used / 1024 / 1024 / 1024,
            total_gb=usage.total / 1024 / 1024 / 1024,
            load_pct=usage.percent,
            read_rate_mbps=round(read_rate, 2) if read_rate else None,
            write_rate_mbps=round(write_rate, 2) if write_rate else None,
        ))

    _prev_disk_time = now

    return ram, disks


# ----------------------------
# MAIN SNAPSHOT
# ----------------------------

async def collect_snapshot() -> SystemSnapshot:
    lhm = await fetch_lhm()
    nvml = read_nvml_gpu()
    ram, disks = read_psutil()

    gpu = GPUMetrics()

    # ---------------- GPU via LHM (AMD + fallback)
    if lhm:
        gpu.core_temp = _find_all_sensors(lhm, ["gpu"], ["core", "temperature"])[0][1] if _find_all_sensors(lhm, ["gpu"], ["core", "temperature"]) else None

        hotspot = _find_all_sensors(lhm, ["gpu"], ["hot spot", "hotspot", "junction"])
        gpu.hotspot_temp = hotspot[0][1] if hotspot else None

        vram_temp = _find_all_sensors(lhm, ["gpu"], ["memory", "vram"])
        gpu.vram_temp = vram_temp[0][1] if vram_temp else None

        fan = _find_all_sensors(lhm, ["gpu"], ["fan"])
        gpu.fan_speed_pct = fan[0][1] if fan else None

    # ---------------- NVML overrides (NVIDIA)
    if nvml:
        gpu.name = nvml.get("name")
        gpu.core_load = nvml.get("core_load")
        gpu.vram_used_mb = nvml.get("vram_used_mb")
        gpu.vram_total_mb = nvml.get("vram_total_mb")
        gpu.power_draw_w = nvml.get("power_draw_w")
        gpu.power_limit_w = nvml.get("power_limit_w")
        gpu.core_clock_mhz = nvml.get("core_clock_mhz")
        gpu.vram_clock_mhz = nvml.get("vram_clock_mhz")

    # ---------------- AMD fallback metrics (LHM only)
    if lhm and not nvml:
        load = _find_all_sensors(lhm, ["gpu"], ["load"])
        gpu.core_load = load[0][1] if load else None

        mem_used = _find_all_sensors(lhm, ["gpu"], ["memory used", "dedicated memory"])
        gpu.vram_used_mb = mem_used[0][1] if mem_used else None

        mem_total = _find_all_sensors(lhm, ["gpu"], ["memory total"])
        gpu.vram_total_mb = mem_total[0][1] if mem_total else None

        power = _find_all_sensors(lhm, ["gpu"], ["power"])
        gpu.power_draw_w = power[0][1] if power else None

    # ---------------- CPU
    cpu = CPUMetrics()

    if lhm:
        cpu_temp = _find_all_sensors(lhm, ["cpu"], ["package", "core average", "temperature"])
        cpu.temp = cpu_temp[0][1] if cpu_temp else None

        cpu_power = _find_all_sensors(lhm, ["cpu"], ["power"])
        cpu.power_w = cpu_power[0][1] if cpu_power else None

        cpu_clock = _find_all_sensors(lhm, ["cpu"], ["core clock"])
        cpu.clock_mhz = cpu_clock[0][1] if cpu_clock else None

    cpu.load = psutil.cpu_percent(interval=None)

    return SystemSnapshot(
        timestamp=time.time(),
        gpu=gpu,
        cpu=cpu,
        ram=ram,
        disks=disks,
    )