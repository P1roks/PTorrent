import asyncio
import logging
import random
from collections import Counter
from pathlib import Path

from bencoding import decode_file
from bittorrent_client.peers_manager import PeersManager
from bittorrent_client.pieces_handler import Pieces
from bittorrent_client.torrent import to_torrent
from bittorrent_client.tracker_manager import Event, TrackerManager
from bittorrent_client.worker import Worker

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)


# mock implementation
class IOManager:
    def __init__(self, download_path: Path, pieces_info: Pieces):
        self.download_path = download_path
        self.pieces_info = pieces_info
        self.logger = logging.getLogger(__name__)

    def initialize_files(self):
        self.logger.info("Initialize files")

    def write_piece(self, index: int, data: bytes):
        self.logger.info("Piece %d saved !!!", index)


class TorrentManager:
    def __init__(self, torrent_path: Path, download_path: Path) -> None:
        self.logger = logging.getLogger(__name__)

        try:
            self.torrent = to_torrent(decode_file(torrent_path))
            self.info_hash = self.torrent.info_hash
            self.peer_id = TorrentManager.__generate_peer_id()
        except Exception as e:
            self.logger.critical("Failed to parse torrent file: %s", e, exc_info=True)
            raise

        self.pieces_info = Pieces.from_hashes(
            hashes=self.torrent.info.pieces,
            piece_length=self.torrent.info.piece_length,
            length=self.torrent.info.length,
        )
        self.total_pieces = len(self.pieces_info.pieces)

        self.io_manager = IOManager(download_path, self.pieces_info)
        self.tracker_manager = TrackerManager(self.torrent, self.peer_id)
        self.peers_manager = PeersManager(
            self.pieces_info,
            self.peer_id,
            self.info_hash,
            self.__on_worker_finished_piece,
        )

        self.peer_tasks: set[asyncio.Task[None]] = set()

        self.is_running = False
        self.downloaded_count = 0
        self.uploaded_bytes = 0
        self.missing_pieces = set(range(self.total_pieces))
        self.tracker_first_request = True

    async def start(self) -> None:
        self.is_running = True
        self.logger.info("Starting TorrentManager")

        # we are running IO operations in a thread pool to prevent blocking
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(None, self.io_manager.initialize_files)

        await self.__tracker_request()

        try:
            # run functions concurrently
            await asyncio.gather(
                self.__download_logic_loop(),
                self.peers_manager.choke_unchoke_loop(),
            )
        except Exception as e:
            self.logger.critical("Unexpected error in main loop: %s", e, exc_info=True)
            self.is_running = False

    async def stop(self) -> None:
        self.is_running = False
        self.logger.info("Stopping TorrentManager")
        await self.peers_manager.stop_all()

    # TODO: send requests periodically, at specific interval returned by tracker
    # (requires modifying TrackerManager)
    async def __tracker_request(self) -> None:
        try:
            self.logger.info("Requesting peers from tracker")

            downloaded = self.downloaded_count * self.torrent.info.piece_length
            left = len(self.missing_pieces) * self.torrent.info.piece_length
            uploaded = self.uploaded_bytes

            event = Event.STARTED if self.tracker_first_request else Event.NONE
            self.logger.debug(
                "Tracker request params: downloaded=%d, left=%d, uploaded=%d, event=%s",
                downloaded,
                left,
                uploaded,
                event.name,
            )

            peers_list = await self.tracker_manager.get_all_peers(
                downloaded,
                left,
                uploaded,
                event,
            )

            if self.tracker_first_request:
                self.tracker_first_request = False

            self.logger.info("Received %d peers from tracker", len(peers_list))
            for peer_ip, peer_port in peers_list:
                task = asyncio.create_task(
                    self.peers_manager.start_worker(peer_ip, peer_port),
                )
                self.peer_tasks.add(task)
                task.add_done_callback(self.peer_tasks.discard)
        except Exception:
            self.logger.exception("Error in tracker announce request")

    async def __download_logic_loop(self) -> None:
        while self.is_running:
            try:
                if not self.missing_pieces:
                    self.logger.info("Download complete")
                    await self.stop()
                    continue

                worker = self.peers_manager.get_free_worker()

                if worker:
                    piece_idx = self.__get_rarest_missing_piece(worker)

                    if piece_idx is not None:
                        try:
                            self.logger.debug(
                                "Assigning Piece %d to %s",
                                piece_idx,
                                worker.peer_ip,
                            )
                            await worker.assign_piece(piece_idx)
                        except Exception:
                            self.logger.exception(
                                "Failed to assign piece %d to %s",
                                piece_idx,
                                worker.peer_ip,
                            )
                    else:
                        self.logger.debug(
                            "Worker %s has no pieces we need",
                            worker.peer_ip,
                        )

                # prevent busy-looping
                await asyncio.sleep(0.1)
            except Exception:
                self.logger.exception("Error in download logic loop")
                await asyncio.sleep(5)

    # we choose rarest piece to download first
    def __get_rarest_missing_piece(self, target_worker: Worker) -> int | None:
        if not target_worker.peer_bitfield:
            self.logger.debug("Target worker %s has no bitfield", target_worker.peer_ip)
            return None

        candidates = [
            idx for idx in self.missing_pieces if target_worker.has_piece(idx)
        ]

        if not candidates:
            self.logger.debug(
                "No candidate pieces found for worker %s",
                target_worker.peer_ip,
            )
            return None

        frequency = Counter()

        for w in self.peers_manager.workers:
            if not w.is_alive() or not w.peer_bitfield:
                continue

            for idx in candidates:
                if w.has_piece(idx):
                    frequency[idx] += 1

        return min(candidates, key=lambda c: frequency[c])

    def __on_worker_finished_piece(self, index: int, data: bytes) -> None:
        self.logger.debug("Worker finished piece %d", index)
        self.io_manager.write_piece(index, data)

        if index in self.missing_pieces:
            self.logger.info("Piece %d downloaded and verified successfully", index)
            self.missing_pieces.remove(index)
            self.downloaded_count += 1

            self.pieces_info.pieces[index].downloaded = True

            self.logger.debug("Sending 'HAVE' to all workers for piece %d", index)
            for worker in self.peers_manager.workers:
                if worker.is_alive():
                    task = asyncio.create_task(worker.send_have(index))
                    self.peer_tasks.add(task)
                    task.add_done_callback(self.peer_tasks.discard)

    @staticmethod
    def __generate_peer_id() -> str:
        return f"-PT0001-{random.randint(100000000000, 999999999999)}"
