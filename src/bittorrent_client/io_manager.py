import asyncio
import logging
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from pathlib import Path

from bittorrent_client.pieces_handler import BlockStatus, Pieces
from bittorrent_client.torrent import MultiFileMode, SingleFileMode


class IOManager:
    def __init__(
        self,
        download_path: Path,
        pieces_info: Pieces,
        file_structure: SingleFileMode | MultiFileMode,
    ) -> None:
        self.executor = ThreadPoolExecutor(max_workers=6)
        self.download_path = download_path
        self.pieces_info = pieces_info
        self.file_structure = file_structure
        self.logger = logging.getLogger(__name__)

        # stores item of format: ((piece_idx, begin, length), bytes)
        self.cached_reads: list[tuple[tuple[int, int, int], bytes]] = []
        # only cache 5 last reads
        self.max_cached_reads = 5

    def initialize_files(self) -> None:
        match self.file_structure:
            case SingleFileMode(filename=filename, length=length):
                file_path = self.download_path / filename
                file_path.parent.mkdir(parents=True, exist_ok=True)
                with file_path.open("wb") as out_file:
                    if length > 0:
                        out_file.seek(length - 1)
                        out_file.write(b"\0")
            case MultiFileMode(dir_name=dir_name, files=files):
                base_path = self.download_path / dir_name
                # ensure that the download directory does not exist
                while base_path.exists():
                    base_path = base_path.with_name(base_path.name + "_")
                self.file_structure.dir_name = Path(base_path.name)

                base_path.mkdir(parents=True)

                for file in files:
                    file_path = base_path / file.path
                    file_path.parent.mkdir(parents=True, exist_ok=True)
                    with file_path.open("wb") as out_file:
                        if file.length > 0:
                            out_file.seek(file.length - 1)
                            out_file.write(b"\0")

    async def write_piece(self, index: int, data: bytes) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(
            self.executor,
            partial(self.__write_piece_blocking, index, data),
        )

    def __write_piece_blocking(self, index: int, data: bytes) -> None:
        standard_piece_length = self.pieces_info.pieces[0].length
        piece_begin = index * standard_piece_length
        piece_end = piece_begin + self.pieces_info.pieces[index].length

        match self.file_structure:
            case SingleFileMode(filename=filename):
                file_path = self.download_path / filename
                with file_path.open("r+b") as out_file:
                    out_file.seek(piece_begin)
                    out_file.write(data)

            case MultiFileMode(dir_name=dir_name, files=files):
                base_path = self.download_path / dir_name

                file_start = 0

                for file in files:
                    # if the starting point of the current file is
                    # past the end of current piece
                    # then we know that all that should be written, was written
                    if file_start >= piece_end:
                        break

                    file_end = file_start + file.length

                    # check if [piece_begin, piece_end]
                    # and [file_start, file_end] overlap
                    if piece_begin < file_end and piece_end > file_start:
                        start_overlap = max(piece_begin, file_start)
                        end_overlap = min(piece_end, file_end)

                        data_from = start_overlap - piece_begin
                        data_to = data_from + end_overlap - start_overlap
                        file_seek_pos = start_overlap - file_start

                        chunk = data[data_from:data_to]

                        file_path = base_path / file.path
                        with file_path.open("r+b") as out_file:
                            out_file.seek(file_seek_pos)
                            out_file.write(chunk)

                    file_start += file.length

        self.logger.info("Piece %d saved !!!", index)

    async def fetch_block(self, index: int, begin: int, length: int) -> bytes | None:
        # if this has happened then something has gone horribly wrong
        if any(
            block != BlockStatus.DOWNLOADED
            for block in self.pieces_info.pieces[index].blocks_status
        ):
            return None

        # requested block was too long
        if begin + length > self.pieces_info.pieces[index].length:
            return None

        for (
            cached_index,
            cached_begin,
            cached_length,
        ), cached_bytes in self.cached_reads:
            cached_end = cached_begin + cached_length
            req_end = begin + length
            if (
                index == cached_index
                and cached_begin <= begin
                and cached_end >= req_end
            ):
                offset = begin - cached_begin
                return cached_bytes[offset : offset + length]

        # fetching 64 KB around the desired block is beneficial
        # since requests for subsequents blocks are very likely to happen
        piece_len = self.pieces_info.pieces[index].length
        read_window = 64 * 1024

        fetched_begin = max(0, begin - read_window)
        fetched_end = min(piece_len, begin + length + read_window)
        fetched_length = fetched_end - fetched_begin

        loop = asyncio.get_running_loop()
        fetched_bytes = await loop.run_in_executor(
            self.executor,
            partial(self.__fetch_block_blocking, index, fetched_begin, fetched_length),
        )
        self.cached_reads.append(
            ((index, fetched_begin, fetched_length), fetched_bytes),
        )

        if len(self.cached_reads) > self.max_cached_reads:
            self.cached_reads.pop(0)

        offset = begin - fetched_begin
        return fetched_bytes[offset : offset + length]

    def __fetch_block_blocking(self, index: int, begin: int, length: int) -> bytes:
        standard_piece_length = self.pieces_info.pieces[0].length
        # only the last piece can be shorter
        block_begin = standard_piece_length * index + begin
        block_end = block_begin + length

        match self.file_structure:
            case SingleFileMode(filename=filename):
                file_path = self.download_path / filename
                with file_path.open("rb") as in_file:
                    in_file.seek(block_begin)
                    return in_file.read(length)

            # all comments from write_file also apply here
            case MultiFileMode(dir_name=dir_name, files=files):
                base_path = self.download_path / dir_name

                file_start = 0

                piece = b""
                for file in files:
                    if file_start >= block_end:
                        break

                    file_end = file_start + file.length

                    if block_begin < file_end and block_end > file_start:
                        start_overlap = max(block_begin, file_start)
                        end_overlap = min(block_end, file_end)

                        data_length = end_overlap - start_overlap
                        file_seek_pos = start_overlap - file_start

                        file_path = base_path / file.path
                        with file_path.open("rb") as in_file:
                            in_file.seek(file_seek_pos)
                            piece += in_file.read(data_length)

                    file_start += file.length

                return piece
