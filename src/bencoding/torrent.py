import hashlib

from dataclasses import dataclass
from typing import Any, Self

from bencoding.encode import bencode
from bencoding.typedefs import Bencode, BencodeDict


def convert_to_parsable_dict(unparsable: BencodeDict) -> dict[str, Any]:
    return {
        # replace needed for fields like "piece length" or "announce-list"
        k.decode().replace(" ", "_").replace("-","_"): v
        for k, v in unparsable.items()
    }

@dataclass
class SingleFile:
    length: int

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, int):
            err_msg = "Single file mode must have length of type int"
            raise TypeError(err_msg)
        return cls(length=data)

@dataclass
class MultiFile:
    length: int
    path: list[bytes]

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, dict):
            err_msg = "Multifile must be a dictionary"
            raise TypeError(err_msg)

        parsable = convert_to_parsable_dict(data)
        valid_keys = cls.__annotations__.keys()
        filtered = {k: v for k, v in parsable.items() if k in valid_keys}
        return cls(**filtered)

@dataclass
class Info:
    piece_length: int
    name: bytes
    pieces: bytes
    file: SingleFile | list[MultiFile]
    private: int | None = None

    @classmethod
    def from_bencode(cls, data: Bencode) -> Self:
        if not isinstance(data, dict):
            err_msg = "Topmost structure of info must be a dictionary"
            raise TypeError(err_msg)

        parsable = convert_to_parsable_dict(data)

        #MutliFile
        if "files" in parsable:
            unparsed_files = parsable.pop("files")
            parsable["file"] = [MultiFile.from_bencode(file) for file in unparsed_files]
        else:
            unparsed_files = parsable.pop("length")
            parsable["file"] = SingleFile.from_bencode(unparsed_files)

        valid_keys = cls.__annotations__.keys()
        filtered = {k: v for k, v in parsable.items() if k in valid_keys}
        return cls(**filtered)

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
