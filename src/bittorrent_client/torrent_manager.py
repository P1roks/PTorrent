import asyncio
import logging
import random
from pathlib import Path

from bittorrent_client.io_manager import IOManager
from bittorrent_client.peers_manager import PeersManager
from bittorrent_client.pieces_handler import BlockStatus, Pieces
from bittorrent_client.torrent import Torrent
from bittorrent_client.torrent_state import TorrentState, TorrentStatus
from bittorrent_client.tracker_manager import Event, TrackerManager


class TorrentManager:
    def __init__(self, torrent: Torrent, download_path: Path) -> None:
        self.logger = logging.getLogger(__name__)

        self.torrent = torrent
        self.info_hash = self.torrent.info_hash
        self.peer_id = TorrentManager.__generate_peer_id()

        self.pieces_info = Pieces.from_hashes(
            hashes=self.torrent.info.pieces,
            piece_length=self.torrent.info.piece_length,
            length=self.torrent.info.length,
        )
        self.total_pieces = len(self.pieces_info.pieces)

        self.state = TorrentState(
            total_size=self.pieces_info.length,
        )
        self.io_manager = IOManager(
            download_path,
            self.pieces_info,
            self.torrent.info.file,
        )
        self.tracker_manager = TrackerManager(self.torrent, self.peer_id)
        self.peers_manager = PeersManager(
            self.pieces_info,
            self.peer_id,
            self.info_hash,
            self.__on_worker_finished_piece,
            self.__on_worker_failed_piece,
            self.io_manager.fetch_block,
            self.state.set_total_and_connected_peer_count,
        )

        self.is_running = False
        self.downloaded_count = 0
        self.uploaded_bytes = 0
        self.missing_pieces = set(range(self.total_pieces))
        self.ongoing_pieces = set()

    async def start(self) -> None:
        self.is_running = True
        self.logger.info("Starting TorrentManager")

        # this is blocking but running it using asyncio's run_in_executor
        # would be incorrent, since the program later relies on the files existence
        self.io_manager.initialize_files()

        await self.__tracker_request()

        self.state.status = TorrentStatus.DOWNLOADING

        try:
            # run functions concurrently
            await asyncio.gather(
                self.__download_logic_loop(),
                self.peers_manager.manage_connections_loop(),
            )
        except Exception as e:
            self.logger.critical("Unexpected error in main loop: %s", e, exc_info=True)
            self.is_running = False

    async def stop(self) -> None:
        self.is_running = False
        self.logger.info("Stopping TorrentManager")
        await self.peers_manager.stop_all()

    async def __tracker_request(self) -> None:
        try:
            self.logger.info("Requesting peers from tracker")

            downloaded = self.downloaded_count * self.torrent.info.piece_length
            left = len(self.missing_pieces) * self.torrent.info.piece_length
            uploaded = self.uploaded_bytes

            event = Event.STARTED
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

            self.logger.info("Received %d peers from tracker", len(peers_list))

            self.peers_manager.start_connecting_to_peers(peers_list)
        except Exception:
            self.logger.exception("Error in tracker announce request")

    async def __download_logic_loop(self) -> None:
        while self.is_running:
            try:
                if not self.missing_pieces:
                    self.logger.info("Download complete")
                    await self.stop()
                    continue

                piece_idx = self.peers_manager.get_rarest_missing_piece(
                    self.missing_pieces,
                    self.ongoing_pieces,
                )
                if piece_idx is None:
                    self.logger.debug("No pieces to download")
                    await asyncio.sleep(5)
                    continue

                worker = self.peers_manager.find_worker_for_piece(piece_idx)
                if not worker:
                    self.logger.debug(
                        "No free workers have the rarest piece %d",
                        piece_idx,
                    )
                    await asyncio.sleep(1)
                    continue

                try:
                    self.ongoing_pieces.add(piece_idx)
                    self.logger.debug(
                        "Assigning Piece %d to %s",
                        piece_idx,
                        worker.peer_ip,
                    )
                    await worker.assign_piece(piece_idx)
                except Exception:
                    if piece_idx in self.ongoing_pieces:
                        self.ongoing_pieces.remove(piece_idx)
                    self.logger.exception(
                        "Failed to assign piece %d to %s",
                        piece_idx,
                        worker.peer_ip,
                    )

            except Exception:
                self.logger.exception("Error in download logic loop")
                await asyncio.sleep(5)

    def __on_worker_failed_piece(self, index: int) -> None:
        self.logger.debug("Worker failed piece %d", index)

        if index in self.ongoing_pieces:
            self.ongoing_pieces.remove(index)

        piece = self.pieces_info.pieces[index]
        # reset piece
        piece.blocks_status = [BlockStatus.MISSING] * len(piece.blocks_status)

    async def __on_worker_finished_piece(self, index: int, data: bytes) -> None:
        self.logger.debug("Worker finished piece %d", index)
        await self.io_manager.write_piece(index, data)
        self.state.downloaded_bytes += len(data)

        if index in self.ongoing_pieces:
            self.ongoing_pieces.remove(index)

        if index in self.missing_pieces:
            self.logger.info("Piece %d downloaded and verified successfully", index)
            self.missing_pieces.remove(index)
            self.downloaded_count += 1

            self.pieces_info.pieces[index].downloaded = True

            self.peers_manager.broadcast_have(index)

    @staticmethod
    def __generate_peer_id() -> str:
        return f"-PT0001-{random.randint(100000000000, 999999999999)}"
