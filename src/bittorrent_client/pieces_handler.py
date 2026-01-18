from dataclasses import dataclass
from enum import Enum
from typing import Self
from math import ceil


class Block_Status(Enum):
    MISSING = 0
    PENDING = 1
    DOWNLOADED = 2

@dataclass
class Piece:
    hash: bytes
    length: int
    blocks_status: list[Block_Status]
    block_length: int = 1024 * 16 # 16KB
    downloaded: bool = False

    def get_block_begin_length(self, block_idx: int) -> tuple[int, int]:
        last_block_idx = len(self.blocks_status) - 1
        block_begin = block_idx * self.block_length
        # the requested block is the last block, which can be shorter
        if block_idx == last_block_idx:
            last_block_length = self.length - block_idx * self.block_length
            return (block_begin, last_block_length)

        return (block_begin, self.block_length)

    def change_block_status(self, block_idx: int, new_status: Block_Status) -> None:
        self.blocks_status[block_idx] = new_status

@dataclass
class Pieces:
    pieces: list[Piece]
    length: int

    @classmethod
    def from_hashes(cls, hashes: list[bytes], piece_length: int, length: int) -> Self:
        pieces = []
        BLOCK_LENGTH = 16 * 1024

        remaining_length = length
        for hash in hashes:
            # last piece is usually shorter
            curr_piece_length = piece_length if remaining_length - piece_length >= 0 else remaining_length
            remaining_length -= piece_length
            # Each block is 16KB, but last block can be shorter, hence the ceil
            no_blocks = ceil(curr_piece_length / BLOCK_LENGTH)
            pieces.append(
                Piece(
                    hash=hash,
                    length=curr_piece_length,
                    blocks_status=[Block_Status.MISSING] * no_blocks,
                    block_length=BLOCK_LENGTH
                )
            )

        return cls(pieces=pieces, length=length)
