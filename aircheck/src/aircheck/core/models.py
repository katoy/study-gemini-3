from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from pathlib import Path

from aircheck.core.timeutil import now_jst


class ServiceType(StrEnum):
    RADIKO = "radiko"
    RADIRU = "radiru"
    RADIRU_ONDEMAND = "radiru_ondemand"
    RADIRU_GOGAKU = "radiru_gogaku"


class OutputFormat(StrEnum):
    M4A = "m4a"
    MP3 = "mp3"


class PlayerBackend(StrEnum):
    AUTO = "auto"
    VLC = "vlc"
    IINA = "iina"
    MPV = "mpv"
    FFPLAY = "ffplay"


class SaveTarget(StrEnum):
    LOCAL = "local"
    GDRIVE = "gdrive"


class RecordingStatus(StrEnum):
    PENDING = "pending"
    RECORDING = "recording"
    UPLOADING = "uploading"
    FINISHED = "finished"
    CANCELED = "canceled"
    ERROR = "error"


@dataclass(slots=True)
class AreaInfo:
    area_id: str
    name: str
    service: ServiceType
    area_key: str = ""  # NHK areakey (e.g., "130" for Tokyo)


@dataclass(slots=True)
class Station:
    station_id: str
    name: str
    service: ServiceType
    area_id: str = ""
    logo_url: str = ""
    stream_url: str = ""
    areafree: bool = False
    timefree: bool = False
    channel_key: str = ""  # NHK service key (r1/fm)

    def favorite_key(self) -> str:
        return f"{self.service.value}:::{self.area_id}:::{self.station_id}"

    def to_dict(self) -> dict:
        return {
            "station_id": self.station_id,
            "name": self.name,
            "service": self.service.value,
            "area_id": self.area_id,
            "logo_url": self.logo_url,
            "stream_url": self.stream_url,
            "areafree": self.areafree,
            "timefree": self.timefree,
            "channel_key": self.channel_key,
        }

    @classmethod
    def from_dict(cls, data: dict) -> Station:
        return cls(
            station_id=str(data.get("station_id", "")),
            name=str(data.get("name", "")),
            service=ServiceType(data.get("service", ServiceType.RADIKO.value)),
            area_id=str(data.get("area_id", "")),
            logo_url=str(data.get("logo_url", "")),
            stream_url=str(data.get("stream_url", "")),
            areafree=bool(data.get("areafree", False)),
            timefree=bool(data.get("timefree", False)),
            channel_key=str(data.get("channel_key", "")),
        )


@dataclass(slots=True)
class Program:
    station_id: str
    station_name: str
    service: ServiceType
    title: str
    start_time: datetime
    end_time: datetime
    sub_title: str = ""
    description: str = ""
    performer: str = ""
    image_url: str = ""
    can_timefree: bool = False
    stream_url: str = ""

    @property
    def is_on_air(self) -> bool:
        now = now_jst()
        return self.start_time <= now < self.end_time

    @property
    def is_past(self) -> bool:
        now = now_jst()
        return self.end_time <= now

    @property
    def time_range_str(self) -> str:
        return f"{self.start_time.strftime('%H:%M')} - {self.end_time.strftime('%H:%M')}"


@dataclass(slots=True)
class OnDemandSeries:
    site_id: str
    corner_site_id: str
    title: str
    corner_name: str = ""
    thumbnail_url: str = ""
    onair_date: str = ""
    is_gogaku: bool = False

    @property
    def display_title(self) -> str:
        if self.corner_name and self.corner_name not in self.title:
            return f"{self.title} {self.corner_name}"
        return self.title


@dataclass(slots=True)
class OnDemandEpisode:
    series_title: str
    episode_title: str
    stream_url: str
    onair_date: str = ""
    closing_date: str = ""
    duration_sec: int = 0
    start_time: datetime | None = None


@dataclass(slots=True)
class RecordingProgress:
    job_id: str
    status: RecordingStatus
    size: str = ""
    time: str = "00:00:00.00"
    bitrate: str = ""
    speed: str = ""
    output_path: Path | None = None
    error_message: str = ""


@dataclass(slots=True)
class RecordingJob:
    job_id: str
    title: str
    station_name: str
    service: ServiceType
    stream_url: str
    output_path: Path
    output_format: OutputFormat = OutputFormat.M4A
    headers: dict[str, str] = field(default_factory=dict, repr=False)
    duration_sec: int | None = None
    is_timefree: bool = False
    status: RecordingStatus = RecordingStatus.PENDING
    progress: RecordingProgress | None = None
