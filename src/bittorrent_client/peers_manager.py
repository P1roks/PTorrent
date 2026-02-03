import asyncio
import logging
import random
from collections import Counter
from collections.abc import Awaitable, Callable

from bittorrent_client.pieces_handler import Pieces
from bittorrent_client.worker import Worker


class PeersManager:
    def __init__(
        self,
        pieces: Pieces,
        peer_id: str,
        info_hash: bytes,
        on_worker_finished_piece: Callable[[int, bytes], Awaitable[None]],
        on_worker_failed_piece: Callable[[int], None],
        on_block_requested: Callable[[int, int, int], Awaitable[bytes | None]],
        set_total_and_connected_peer_count: Callable[[int, int], None],
    ) -> None:
        self.pieces = pieces
        self.workers: list[Worker] = []
        self.workers_tasks: set[asyncio.Task[None]] = set()
        self.peer_limit = 20
        self.__is_running = True
        self.logger = logging.getLogger("PeersManager")

        self.candidate_peers: asyncio.Queue[tuple[str, int]] = asyncio.Queue()
        self.pending_peers: set[tuple[str, int]] = set()

        self.peer_id = peer_id
        self.info_hash = info_hash

        self.__set_total_and_connected_peer_count = set_total_and_connected_peer_count
        self.__on_worker_finished_piece = on_worker_finished_piece
        self.__on_worker_failed_piece = on_worker_failed_piece
        self.__on_block_requested = on_block_requested

    def start_connecting_to_peers(self, peers: list[tuple[str, int]]) -> None:
        for peer in peers:
            self.candidate_peers.put_nowait(peer)

        task = asyncio.create_task(self.__fill_free_slots())
        self.workers_tasks.add(task)
        task.add_done_callback(self.workers_tasks.discard)

    async def __fill_free_slots(self) -> None:
        active_count = len(self.workers)
        pending_count = len(self.pending_peers)
        slots_needed = self.peer_limit - (active_count + pending_count)

        self.__set_total_and_connected_peer_count(
            active_count + pending_count,
            active_count,
        )

        if slots_needed <= 0:
            return

        self.logger.debug(
            "Connected workers=%d, Pending=%d Connecting to %d new peers",
            active_count,
            pending_count,
            slots_needed,
        )

        for _ in range(slots_needed):
            if self.candidate_peers.empty():
                break

            peer = self.candidate_peers.get_nowait()
            peer_ip, _ = peer

            if (peer in self.pending_peers) or any(
                w.peer_ip == peer_ip for w in self.workers
            ):
                continue

            self.pending_peers.add(peer)

            task = asyncio.create_task(self.__connect_worker_wrapper(peer))
            self.workers_tasks.add(task)
            task.add_done_callback(self.workers_tasks.discard)

    async def __connect_worker_wrapper(self, peer: tuple[str, int]) -> None:
        peer_ip, peer_port = peer
        try:
            connected = await self.start_worker(peer_ip, peer_port)
            if not connected:
                self.candidate_peers.put_nowait(peer)
        except Exception:  # noqa: BLE001 just to be sure
            self.candidate_peers.put_nowait(peer)
        finally:
            self.pending_peers.discard(peer)

    async def start_worker(self, peer_ip: str, port: int) -> bool:
        self.logger.info("Trying to connect to %s:%d", peer_ip, port)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(peer_ip, port),
                timeout=5,
            )

            worker = Worker(
                reader,
                writer,
                peer_ip,
                port,
                self.pieces,
                self.peer_id,
                self.info_hash,
                on_piece_complete=self.__on_worker_finished_piece,
                on_piece_failed=self.__on_worker_failed_piece,
                on_worker_closed=self.__on_worker_closed,
                on_block_requested=self.__on_block_requested,
            )

            self.workers.append(worker)

            task = asyncio.create_task(worker.run())
            self.workers_tasks.add(task)
            task.add_done_callback(self.workers_tasks.discard)

            self.logger.info("Successfully started worker for %s:%d", peer_ip, port)
            return True
        except (TimeoutError, OSError) as e:
            self.logger.warning("Failed to connect to %s:%d - %s", peer_ip, port, e)
        except Exception:
            self.logger.exception(
                "Unexpected error starting worker for %s:%d",
                peer_ip,
                port,
            )
        return False

    def find_worker_for_piece(self, piece_idx: int) -> Worker | None:
        for worker in self.workers:
            if (
                worker.is_alive()
                and worker.current_piece_idx is None
                and not worker.peer_choking
                and worker.has_piece(piece_idx)
            ):
                return worker
        return None

    def get_rarest_missing_piece(
        self,
        missing_pieces: set[int],
        ongoing_pieces: set[int],
    ) -> int | None:
        candidate_pieces = missing_pieces.difference(ongoing_pieces)
        if not candidate_pieces:
            return None

        frequency = Counter()
        available_workers = [
            w
            for w in self.workers
            if w.is_alive() and not w.peer_choking and w.peer_bitfield
        ]

        for worker in available_workers:
            for piece_idx in candidate_pieces:
                if worker.has_piece(piece_idx):
                    frequency[piece_idx] += 1

        if not frequency:
            return None

        min_freq = min(frequency.values())
        rarest_pieces = [p for p, freq in frequency.items() if freq == min_freq]

        # if some pieces have same frequency, the standard bittorrent strategy
        # is to pick one randomly, to ensure we don't pick same piece as every
        # other peer
        return random.choice(rarest_pieces)

    def __on_worker_closed(self, worker: Worker) -> None:
        self.logger.info("Worker for %s has been closed", worker.peer_ip)
        if worker in self.workers:
            self.workers.remove(worker)

        self.candidate_peers.put_nowait((worker.peer_ip, worker.port))

    async def manage_connections_loop(self) -> None:
        self.logger.info("Starting global peers manager loop")
        while self.__is_running:
            await self.__fill_free_slots()
            # wait 10 seconds to avoid choking/unchoking too often
            await asyncio.sleep(10)
            if not self.__is_running:
                break

            try:
                self.__run_choking_algorithm()
            except Exception:
                self.logger.exception("Error in peers manager loop")

    def __run_choking_algorithm(self) -> None:
        if not self.workers:
            return

        interested_workers = [
            w for w in self.workers if w.is_alive() and w.peer_interested
        ]
        if not interested_workers:
            self.logger.debug("Choke loop: no interested workers")
            return

        # sort workers by how much bytes we downloaded from them, which is essentially
        # sorting by download speed
        interested_workers.sort(key=lambda w: w.downloaded_bytes, reverse=True)

        # reset downloaded_bytes for next measurement
        for w in self.workers:
            w.downloaded_bytes = 0

        # unchoke 4 best peers
        unchoke_slots = 4
        unchoke_set = set(interested_workers[:unchoke_slots])

        # unchoke random peer to discover better speed (optimistic unchoke)
        rest = interested_workers[unchoke_slots:]
        if rest:
            unchoke_set.add(random.choice(rest))

        for w in self.workers:
            if not w.is_alive():
                continue

            should_unchoke = w in unchoke_set

            if should_unchoke and w.am_choking:
                self.logger.info("Unchoking peer %s", w.peer_ip)
                w.am_choking = False

                task = asyncio.create_task(w.send_choke(False))
                self.workers_tasks.add(task)
                task.add_done_callback(self.workers_tasks.discard)
            elif not should_unchoke and not w.am_choking:
                self.logger.info("Choking peer %s", w.peer_ip)
                w.am_choking = True

                task = asyncio.create_task(w.send_choke(True))
                self.workers_tasks.add(task)
                task.add_done_callback(self.workers_tasks.discard)

    def broadcast_have(self, piece_idx: int) -> None:
        self.logger.debug("Sending 'HAVE' to all workers for piece %d", piece_idx)
        for worker in self.workers:
            if worker.is_alive():
                task = asyncio.create_task(worker.send_have(piece_idx))
                self.workers_tasks.add(task)
                task.add_done_callback(self.workers_tasks.discard)

    async def stop_all(self) -> None:
        self.logger.info("Stopping all workers")
        self.__is_running = False
        for worker in list(self.workers):
            worker.close()
        # wait for workers to close with timeout
        await asyncio.sleep(2)
        self.logger.info("All workers have been stopped")
