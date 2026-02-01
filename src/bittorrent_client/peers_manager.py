import asyncio
import logging
import random
from collections.abc import Awaitable, Callable

from bittorrent_client.pieces_handler import BlockStatus, Pieces
from bittorrent_client.worker import Worker

logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s - %(name)s - %(levelname)s - %(message)s",
)


class PeersManager:
    def __init__(
        self,
        pieces: Pieces,
        peer_id: str,
        info_hash: bytes,
        on_worker_finished_piece: Callable[[int, bytes], Awaitable[None]],
        on_block_requested: Callable[[int, int, int], Awaitable[bytes | None]],
    ) -> None:
        self.pieces = pieces
        self.workers: list[Worker] = []
        self.workers_tasks: set[asyncio.Task[None]] = set()
        self.peer_limit = 50
        self.__is_running = True
        self.logger = logging.getLogger("PeersManager")

        self.peer_id = peer_id
        self.info_hash = info_hash

        self.__on_worker_finished_piece = on_worker_finished_piece
        self.__on_block_requested = on_block_requested

    async def start_worker(self, peer_ip: str, port: int) -> None:
        # dont't connect if at the limit
        if not self.__is_running or len(self.workers) >= self.peer_limit:
            return

        # don't connect to already connected peer
        if any(w.peer_ip == peer_ip for w in self.workers):
            self.logger.debug("Already connected to %s. Skipping", peer_ip)
            return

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

        except (TimeoutError, OSError) as e:
            self.logger.warning("Failed to connect to %s:%d - %s", peer_ip, port, e)
        except Exception:
            self.logger.exception(
                "Unexpected error starting worker for %s:%d",
                peer_ip,
                port,
            )

    def get_free_worker(self) -> Worker | None:
        # find first free unchoked worker
        for w in self.workers:
            if w.is_alive() and w.current_piece_idx is None and not w.peer_choking:
                return w
        return None

    def __on_worker_failed_piece(self, index: int) -> None:
        self.logger.debug("Worker failed piece %d", index)
        piece = self.pieces.pieces[index]
        # reset piece
        piece.blocks_status = [BlockStatus.MISSING] * len(piece.blocks_status)

    def __on_worker_closed(self, worker: Worker) -> None:
        self.logger.info("Worker for %s has been closed", worker.peer_ip)
        if worker in self.workers:
            self.workers.remove(worker)

    async def choke_unchoke_loop(self) -> None:
        self.logger.info("Starting global choke/unchoke loop")
        while self.__is_running:
            # wait 10 seconds to avoid choking/unchoking too often
            await asyncio.sleep(10)
            if not self.__is_running:
                break

            try:
                self.__run_choking_algorithm()
            except Exception:
                self.logger.exception("Error in choke/unchoke loop")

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
        for w in interested_workers:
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

    async def stop_all(self) -> None:
        self.logger.info("Stopping all workers")
        self.__is_running = False
        for worker in list(self.workers):
            worker.close()
        # wait for workers to close with timeout
        await asyncio.sleep(2)
        self.logger.info("All workers have been stopped")
