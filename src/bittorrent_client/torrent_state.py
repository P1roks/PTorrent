from dataclasses import dataclass, field
from enum import Enum, auto
from time import perf_counter


class TorrentStatus(Enum):
    INITALIZING = auto()
    DOWNLOADING = auto()


@dataclass
class DownloadSnapshot:
    downloaded_bytes: int = 0
    timestamp: float = field(default_factory=perf_counter)


@dataclass
class TorrentState:
    name: str = ""
    total_peers: int = 0
    connected_peers: int = 0
    total_size: int = 0
    downloaded_bytes: int = 0
    status: TorrentStatus = TorrentStatus.INITALIZING
    _latest_snapshot: DownloadSnapshot = field(default_factory=DownloadSnapshot)
    _previous_snapshot: DownloadSnapshot = field(default_factory=DownloadSnapshot)

    @property
    def completion_percentage(self) -> float:
        if self.total_size == 0:
            return 0.0
        return (self.downloaded_bytes / self.total_size) * 100

    @property
    def download_speed(self) -> float:
        latest = self._latest_snapshot
        prev = self._previous_snapshot
        time_elapsed = latest.timestamp - prev.timestamp
        bytes_downloaded = latest.downloaded_bytes - prev.downloaded_bytes

        return bytes_downloaded / time_elapsed if time_elapsed != 0.0 else 0.0

    def update_downloaded_snapshot(self) -> None:
        new_latest = DownloadSnapshot(downloaded_bytes=self.downloaded_bytes)
        self._latest_snapshot, self._previous_snapshot = (
            new_latest,
            self._latest_snapshot,
        )

    def set_total_and_connected_peer_count(self, total: int, connected: int) -> None:
        self.connected_peers = connected
        self.total_peers = total
