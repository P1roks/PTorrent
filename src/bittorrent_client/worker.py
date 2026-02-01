import asyncio
import hashlib
import logging
import math
from collections.abc import Awaitable, Callable
from functools import partial

from construct import ConstructError, Container

from bittorrent_client.pieces_handler import BlockStatus, Pieces
from bittorrent_client.structs import (
    PeerHandshake,
    PeerMessage,
    PeerMessageBody,
)


class Worker:
    def __init__(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        peer_ip: str,
        pieces_info: Pieces,
        peer_id: str,
        info_hash: bytes,
        on_piece_complete: Callable[[int, bytes], Awaitable[None]],
        on_piece_failed: Callable[[int], None],
        on_worker_closed: Callable[["Worker"], None],
        on_block_requested: Callable[[int, int, int], Awaitable[bytes | None]],
    ) -> None:
        self.reader = reader
        self.writer = writer
        self.peer_ip = peer_ip
        self.pieces_info = pieces_info
        self.peer_id = peer_id
        self.info_hash = info_hash

        self.on_piece_complete = on_piece_complete
        self.on_piece_failed = on_piece_failed
        self.on_worker_closed = on_worker_closed
        self.on_block_requested = on_block_requested

        self.remote_peer_id: bytes | None = None
        self.am_choking = True
        self.am_interested = False
        self.peer_choking = True
        self.peer_interested = False

        self.peer_bitfield_len = math.ceil(len(self.pieces_info.pieces) / 8)
        self.peer_bitfield: bytearray = bytearray(self.peer_bitfield_len)
        self.current_piece_idx: int | None = None
        self.piece_buffer: bytearray = bytearray()

        self.pending_requests: set[int] = set()
        self.outgoing_requests: dict[tuple[int, int, int], asyncio.Task[None]] = {}
        self.max_pipeline_size = 10

        self.downloaded_bytes = 0
        self.last_keep_alive = asyncio.get_event_loop().time()

        self.__is_alive = True
        self.logger = logging.getLogger(f"Worker-{self.peer_ip}")

    def is_alive(self) -> bool:
        return self.__is_alive

    async def run(self) -> None:
        keep_alive_task = None
        try:
            await self.__perform_handshake()
            keep_alive_task = asyncio.create_task(self.__keep_alive_loop())
            await self.__message_loop()
        except (TimeoutError, asyncio.IncompleteReadError, ConnectionResetError) as e:
            self.logger.warning("Connection lost: %s", e)
        except ConstructError:
            self.logger.exception("Handshake parsing failed")
        except Exception as e:
            self.logger.critical(
                "Unexpected error in worker run loop: %s",
                e,
                exc_info=True,
            )
        finally:
            if keep_alive_task:
                keep_alive_task.cancel()
            self.close()

    async def __perform_handshake(self) -> None:
        self.logger.info("Performing handshake")

        handshake_params = {
            "info_hash": self.info_hash,
            "peer_id": self.peer_id.encode("utf-8"),
        }
        handshake_msg = PeerHandshake.build(handshake_params)

        self.writer.write(handshake_msg)
        await self.writer.drain()

        response = await asyncio.wait_for(self.reader.readexactly(68), timeout=10)
        parsed_response = PeerHandshake.parse(response)

        if parsed_response is None:
            msg = "parsed_response cannot be None"
            raise ValueError(msg)

        if parsed_response.info_hash != self.info_hash:
            msg = "Incorrect info_hash from peer"
            raise ValueError(msg)

        self.remote_peer_id = parsed_response.peer_id
        if self.remote_peer_id is None:
            msg = "peer_id cannot be None"
            raise ValueError(msg)

        self.logger.info(
            "Handshake successful with peer ID: %s",
            self.remote_peer_id.hex(),
        )

    async def __message_loop(self) -> None:
        while self.__is_alive:
            try:
                length_bytes = await asyncio.wait_for(
                    self.reader.readexactly(4),
                    timeout=130,
                )
                length = int.from_bytes(length_bytes, "big")

                if length == 0:
                    self.logger.debug("Received keep-alive")
                    self.last_keep_alive = asyncio.get_event_loop().time()
                    continue

                data = await self.reader.readexactly(length)
                self.last_keep_alive = asyncio.get_event_loop().time()

                message = PeerMessageBody.parse(data)
                if message is None:
                    continue

                await self.handle_message(message)
            except TimeoutError:
                self.logger.warning("Peer timed out (130s), closing connection")
                break
            except ConstructError:
                self.logger.warning("Peer sent invalid message")
                break
            except asyncio.IncompleteReadError:
                self.logger.warning("Incomplete read from peer")
                break
            except Exception:
                self.logger.exception(
                    "Unexpected error in message loop",
                )
                break

    async def handle_message(self, message: Container) -> None:
        handlers = {
            0: self.__on_choke,
            1: self.__on_unchoke,
            2: self.__on_interested,
            3: self.__on_not_interested,
            4: self.__on_have,
            5: self.__on_bitfield,
            6: self.__on_request,
            7: self.__on_piece,
            8: self.__on_cancel,
        }
        handler = handlers.get(message.msg_id)
        if handler:
            self.logger.debug("Received message ID: %d", message.msg_id)
            await handler(message.payload)
        else:
            self.logger.warning("Received unknown message ID: %d", message.msg_id)

    async def __on_choke(self, _: None) -> None:
        self.logger.info("Peer has choked us")
        self.peer_choking = True
        if self.current_piece_idx is not None:
            piece = self.pieces_info.pieces[self.current_piece_idx]
            for block_idx in self.pending_requests:
                piece.change_block_status(block_idx, BlockStatus.MISSING)
            self.pending_requests.clear()

    async def __on_unchoke(self, _: None) -> None:
        self.logger.info("Peer has unchoked us")
        self.peer_choking = False
        await self.__fill_request_pipeline()

    async def __on_interested(self, _: None) -> None:
        self.logger.debug("Peer is interested")
        self.peer_interested = True

    async def __on_not_interested(self, _: None) -> None:
        self.logger.debug("Peer is not interested")
        self.peer_interested = False

    async def __on_have(self, piece_idx: int) -> None:
        self.logger.debug("Peer has piece %d", piece_idx)
        self.__update_bitfield(piece_idx)

        is_missing = not self.pieces_info.pieces[piece_idx].downloaded
        if is_missing and not self.am_interested:
            self.am_interested = True
            await self.send_interested()

    async def __on_bitfield(self, payload: bytes) -> None:
        if len(payload) != self.peer_bitfield_len:
            self.logger.error(
                "Received bitfield of length %d, expected length: %d",
                len(payload),
                self.peer_bitfield_len,
            )
            self.close()
            return
        self.peer_bitfield = bytearray(payload)
        if not self.am_interested and self.__has_needed_pieces():
            self.am_interested = True
            await self.send_interested()

    async def __on_request(self, payload: Container) -> None:
        self.logger.debug("Received request from peer")
        if self.am_choking or not self.peer_interested:
            return

        # do not send blocks bigger than 64KB
        if payload.length > 64 * 1024:
            return
        block = await self.on_block_requested(
            payload.index, payload.begin, payload.length,
        )
        if block is None:
            self.logger.warning("Piece containing block missing!")
            return

        task = asyncio.create_task(self.send_piece(payload.index, payload.begin, block))

        request_key = (payload.index, payload.begin, payload.length)
        self.outgoing_requests[request_key] = task
        task.add_done_callback(partial(self.__on_request_complete, request_key))

    def __on_request_complete(
        self,
        key: tuple[int, int, int],
        task: asyncio.Task,
    ) -> None:
        self.outgoing_requests.pop(key, None)
        try:
            task.result()
        except asyncio.CancelledError:
            self.logger.debug("Request %s cancelled", key)
        except Exception:
            self.logger.exception("Error sending piece %s", key)

    async def __on_piece(self, piece_info: Container) -> None:
        await self.__handle_piece_payload(piece_info)

    async def __on_cancel(self, payload: Container) -> None:
        self.logger.debug("Received cancel from peer")
        request_key = (payload.index, payload.begin, payload.length)
        task = self.outgoing_requests.get(request_key)
        if task:
            self.logger.debug("Cancelling request for %s", request_key)
            task.cancel()

    def __get_bit_mask(self, piece_idx: int) -> tuple[int, int]:
        byte_idx = piece_idx // 8
        # bitfield is in big endian order and piece of index 0 (relative to byte)
        # corresponds to high bit in this byte (which is leftmost bit),
        # hence the subtraction
        bit_offset = 7 - (piece_idx % 8)

        mask = 1 << bit_offset
        return byte_idx, mask

    def has_piece(self, piece_idx: int) -> bool:
        byte_idx, mask = self.__get_bit_mask(piece_idx)
        if byte_idx >= len(self.peer_bitfield):
            return False

        return bool(self.peer_bitfield[byte_idx] & mask)

    def __has_needed_pieces(self) -> bool:
        for i in range(len(self.pieces_info.pieces)):
            if not self.pieces_info.pieces[i].downloaded and self.has_piece(i):
                return True
        return False

    def __update_bitfield(self, piece_idx: int) -> None:
        byte_idx, mask = self.__get_bit_mask(piece_idx)
        if byte_idx < len(self.peer_bitfield):
            self.peer_bitfield[byte_idx] |= mask

    async def assign_piece(self, piece_idx: int) -> None:
        if self.current_piece_idx is not None:
            self.logger.error(
                "Cannot assign piece %d, worker is already busy",
                piece_idx,
            )
            msg = "Worker already busy"
            raise RuntimeError(msg)

        self.logger.info("Assigned to download piece %d", piece_idx)
        self.current_piece_idx = piece_idx
        piece_len = self.pieces_info.pieces[piece_idx].length
        self.piece_buffer = bytearray(piece_len)

        if not self.am_interested:
            self.am_interested = True
            await self.send_interested()

        await self.__fill_request_pipeline()

    # we want to send many block requests at once to speed things up
    async def __fill_request_pipeline(self) -> None:
        if self.peer_choking or self.current_piece_idx is None:
            return

        piece = self.pieces_info.pieces[self.current_piece_idx]

        requests_sent = 0
        for block_idx, status in enumerate(piece.blocks_status):
            if len(self.pending_requests) >= self.max_pipeline_size:
                break

            if status == BlockStatus.MISSING:
                offset, length = piece.get_block_begin_length(block_idx)

                await self.send_request(self.current_piece_idx, offset, length)
                requests_sent += 1

                self.pending_requests.add(block_idx)
                piece.change_block_status(block_idx, BlockStatus.PENDING)

        if requests_sent > 0:
            self.logger.debug(
                "Sent %d block requests for piece %d",
                requests_sent,
                self.current_piece_idx,
            )

    async def __handle_piece_payload(self, piece_info: Container) -> None:
        index = piece_info.index
        begin = piece_info.begin
        block_data = piece_info.block

        if index != self.current_piece_idx:
            self.logger.warning(
                "Received block for piece %d, but currently handling %s",
                index,
                "no piece" if self.current_piece_idx is None else str(self.current_piece_idx),
            )
            return

        piece = self.pieces_info.pieces[index]
        block_idx = begin // piece.block_length

        if block_idx in self.pending_requests:
            self.pending_requests.remove(block_idx)
            piece.change_block_status(block_idx, BlockStatus.DOWNLOADED)

            end = begin + len(block_data)
            self.piece_buffer[begin:end] = block_data
            self.downloaded_bytes += len(block_data)

            self.logger.debug(
                "Received block %d for piece %d. Total blocks downloaded: %d/%d",
                block_idx,
                index,
                len(piece.blocks_status)
                - piece.blocks_status.count(BlockStatus.MISSING)
                - len(self.pending_requests),
                len(piece.blocks_status),
            )

            if all(s == BlockStatus.DOWNLOADED for s in piece.blocks_status):
                await self.__finalize_piece(index)
            else:
                await self.__fill_request_pipeline()
        else:
            self.logger.warning(
                "Received unexpected block %d for piece %d",
                block_idx,
                index,
            )

    async def __finalize_piece(self, index: int) -> None:
        self.logger.info("Piece %d fully downloaded, verifying hash", index)

        loop = asyncio.get_running_loop()
        piece_hash = await loop.run_in_executor(
            None, lambda: hashlib.sha1(self.piece_buffer).digest()
        )

        if piece_hash == self.pieces_info.pieces[index].hash:
            self.logger.info("Hash verification successful for piece %d", index)
            await self.on_piece_complete(index, bytes(self.piece_buffer))
        else:
            self.logger.warning("Hash verification FAILED for piece %d", index)
            self.on_piece_failed(index)

        self.__reset_state()

    def __reset_state(self) -> None:
        self.current_piece_idx = None
        self.piece_buffer = bytearray()
        self.pending_requests.clear()

    async def __send_msg(self, data: bytes) -> None:
        if not self.__is_alive:
            self.logger.warning("Tried to send message to dead peer")
            return

        try:
            self.writer.write(data)
            await self.writer.drain()
        except (ConnectionResetError, BrokenPipeError) as e:
            self.logger.warning("Failed to send message, connection lost: %s", e)
            self.close()

    async def __keep_alive_loop(self) -> None:
        while self.__is_alive:
            # standard recommends sending keep-alive every 2 minutes
            await asyncio.sleep(120) 
            await self.send_keep_alive()

    async def send_keep_alive(self) -> None:
        self.logger.debug("Sending 'KEEP ALIVE'")
        await self.__send_msg(PeerMessage.build({"msg_id": None, "payload": None}))

    async def send_interested(self) -> None:
        self.logger.debug("Sending 'INTERESTED'")
        await self.__send_msg(PeerMessage.build({"msg_id": 2, "payload": None}))

    async def send_request(self, index: int, begin: int, length: int) -> None:
        payload = {"index": index, "begin": begin, "length": length}
        await self.__send_msg(PeerMessage.build({"msg_id": 6, "payload": payload}))

    async def send_have(self, piece_idx: int) -> None:
        self.logger.debug("Sending 'HAVE' for piece %d", piece_idx)
        await self.__send_msg(PeerMessage.build({"msg_id": 4, "payload": piece_idx}))

    async def send_choke(self, choke: bool) -> None:
        msg_id = 0 if choke else 1
        self.logger.debug("Sending choke/unchoke message")
        await self.__send_msg(PeerMessage.build({"msg_id": msg_id, "payload": None}))

    async def send_piece(self, index: int, begin: int, block: bytes) -> None:
        self.logger.debug("Sending piece")
        payload = {"index": index, "begin": begin, "block": block}
        await self.__send_msg(PeerMessage.build({"msg_id": 7, "payload": payload}))

    def close(self) -> None:
        if self.__is_alive:
            self.logger.info("Closing connection")
            self.__is_alive = False
            if self.current_piece_idx is not None:
                self.on_piece_failed(self.current_piece_idx)

            self.writer.close()
            self.on_worker_closed(self)
