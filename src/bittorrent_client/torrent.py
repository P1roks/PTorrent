import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Self

from bencoding import Bencode, BencodeDict, bencode
from bencoding.typedefs import BencodeList


def convert_to_parsable_dict(unparsable: BencodeDict) -> dict[str, Any]:
    return {
        # replace needed for fields like "piece length" or "announce-list"
        k.decode().replace(" ", "_").replace("-", "_"): v
        for k, v in unparsable.items()
    }


@dataclass
class SingleFileMode:
    filename: Path
    length: int

    @classmethod
    def from_bencode(cls, filename: bytes, length: int) -> Self:
        return cls(
            filename=Path(filename.decode()),
            length=length,
        )


@dataclass
class File:
    length: int
    path: Path

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, dict):
            err_msg = "Multifile must be a dictionary"
            raise TypeError(err_msg)

        parsable = convert_to_parsable_dict(data)
        path = Path()
        for single in parsable["path"]:
            path = path / single.decode()
        return cls(
            length=parsable["length"],
            path=path,
        )


@dataclass
class MultiFileMode:
    dir_name: Path
    files: list[File]

    @classmethod
    def from_bencode(cls, dir_name: bytes, files: BencodeList) -> Self:
        base_path = Path(dir_name.decode())
        return cls(
            dir_name=base_path,
            files=[File.from_bencode(data=file) for file in files],
        )


@dataclass
class Info:
    length: int
    piece_length: int
    pieces: list[bytes]
    file: SingleFileMode | MultiFileMode
    private: int | None = None

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, dict):
            err_msg = "Topmost structure of info must be a dictionary"
            raise TypeError(err_msg)

        parsable = convert_to_parsable_dict(data)

        if "files" in parsable:
            file_mode = MultiFileMode.from_bencode(
                dir_name=parsable["name"],
                files=parsable["files"],
            )
            length = sum(file.length for file in file_mode.files)
        elif "length" in parsable:
            file_mode = SingleFileMode.from_bencode(
                length=parsable["length"],
                filename=parsable["name"],
            )
            length = parsable["length"]
        else:
            err_msg = "No file info inside torrent file"
            raise TypeError(err_msg)

        pieces_blob = parsable.get("pieces")
        if pieces_blob is None:
            err_msg = "No pieces inside torrent file"
            raise TypeError(err_msg)

        if len(pieces_blob) % 20 != 0:
            err_msg = "Pieces should be of length that is a multiple of 20"
            raise TypeError(err_msg)

        # divide pieces into an array, where each element is of length 20
        pieces = [pieces_blob[pos : pos + 20] for pos in range(0, len(pieces_blob), 20)]

        return cls(
            length=length,
            piece_length=parsable["piece_length"],
            pieces=pieces,
            file=file_mode,
            private=parsable.get("private"),
        )


@dataclass
class Torrent:
    info: Info
    announce: bytes
    info_hash: bytes
    announce_list: list[list[bytes]] | None = None
    creation_date: int | None = None
    created_by: bytes | None = None
    comment: bytes | None = None
    url_list: list[bytes] | None = None

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, dict):
            err_msg = "Topmost structure of a torrent file must be a dictionary"
            raise TypeError(err_msg)

        parsable = convert_to_parsable_dict(data)

        info_dict = parsable.pop("info")
        if not isinstance(info_dict, dict):
            err_msg = "Could not find info dictionary"
            raise TypeError(err_msg)

        parsable["info_hash"] = hashlib.sha1(bencode(info_dict)).digest()
        parsable["info"] = Info.from_bencode(info_dict)

        # single value -> list with single element
        if isinstance(parsable.get("url_list"), bytes):
            parsable["url_list"] = [parsable["url_list"]]

        valid_keys = cls.__annotations__.keys()
        filtered = {k: v for k, v in parsable.items() if k in valid_keys}
        return cls(**filtered)


def to_torrent(data: Bencode) -> Torrent:
    try:
        return Torrent.from_bencode(data)
    except TypeError as err:
        # e.g. Info.__init__() missing 1 required positional argument: 'length'
        missing_args = re.findall(r"'\w+'", repr(err))
        if len(missing_args) == 1:
            err_msg = f"No {missing_args[0]} in Torrent file"
            raise TypeError(err_msg) from None
        raise
