from pydantic import BaseModel
from typing import Optional


class GPUMetrics(BaseModel):
    core_temp: Optional[float] = None       # °C
    hotspot_temp: Optional[float] = None    # °C
    vram_temp: Optional[float] = None       # °C
    core_load: Optional[float] = None       # %
    vram_used_mb: Optional[float] = None    # MB
    vram_total_mb: Optional[float] = None   # MB
    power_draw_w: Optional[float] = None    # W
    power_limit_w: Optional[float] = None   # W
    core_clock_mhz: Optional[float] = None  # MHz
    vram_clock_mhz: Optional[float] = None  # MHz
    fan_speed_pct: Optional[float] = None   # %
    name: Optional[str] = None


class CPUMetrics(BaseModel):
    temp: Optional[float] = None            # °C (package/avg)
    load: Optional[float] = None            # %
    power_w: Optional[float] = None         # W
    clock_mhz: Optional[float] = None       # MHz


class RAMMetrics(BaseModel):
    used_mb: Optional[float] = None
    total_mb: Optional[float] = None
    load_pct: Optional[float] = None


class DiskMetrics(BaseModel):
    name: str
    used_gb: Optional[float] = None
    total_gb: Optional[float] = None
    load_pct: Optional[float] = None
    read_rate_mbps: Optional[float] = None
    write_rate_mbps: Optional[float] = None


class SystemSnapshot(BaseModel):
    timestamp: float
    gpu: GPUMetrics
    cpu: CPUMetrics
    ram: RAMMetrics
    disks: list[DiskMetrics]