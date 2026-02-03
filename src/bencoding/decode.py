from pathlib import Path

from bencoding.typedefs import Bencode, BencodeDict, BencodeList


class BencodeDecoder:
    def __init__(self, data: bytes) -> None:
        self.position = 0
        self.data = data

    def _peek(self) -> bytes:
        if self.position < len(self.data):
            return self.data[self.position : self.position + 1]
        err_msg = "Unexpected end of file!"
        raise ValueError(err_msg)

    def _next(self) -> bytes:
        current_byte = self._peek()
        self.position += 1
        return current_byte

    @staticmethod
    def _bytes_to_int(byte_seq: bytes) -> int:
        is_negative = False

        if len(byte_seq) == 0:
            err_msg = "Provided sequence cannot be empty"
            raise ValueError(err_msg)

        if byte_seq[0] == ord("-"):
            is_negative = True
            byte_seq = byte_seq[1:]
            # Sequences "-" and "-0" are incorrect
            if len(byte_seq) == 0 or byte_seq[0] == ord("0"):
                err_msg = f"Provided sequence: {byte_seq!s} is invalid"
                raise ValueError(err_msg)

        # sequence can only have leading zero, if it represents the number 0
        if len(byte_seq) > 1 and byte_seq[0] == ord("0"):
            err_msg = f"Provided sequence: {byte_seq!s} cannot have leading zeros"
            raise ValueError(err_msg)

        res = int(byte_seq)
        return -res if is_negative else res

    def _read_to_delimiter(self, delimiter: int) -> bytes:
        end = self.data.find(delimiter, self.position)
        if end == -1:
            err_msg = f"Delimiter {delimiter} not found"
            raise ValueError(err_msg)

        sequence = self.data[self.position : end]
        # advance current postion to the first byte after delimiter
        self.position = end + 1
        return sequence

    def _read_n(self, no_bytes: int) -> bytes:
        if no_bytes < 0:
            err_msg = "Cannot read negative amount of bytes"
            raise ValueError(err_msg)

        sequence = self.data[self.position : self.position + no_bytes]
        if len(sequence) != no_bytes:
            err_msg = f"Could not read {no_bytes} bytes"
            raise ValueError(err_msg)
        # advance current postion to the first byte after the read bytes
        self.position = self.position + no_bytes
        return sequence

    def _decode_int(self) -> int:
        # advance past the beginning of int
        self._next()
        return BencodeDecoder._bytes_to_int(self._read_to_delimiter(ord("e")))

    def _decode_bytestr(self) -> bytes:
        no_bytes = BencodeDecoder._bytes_to_int(self._read_to_delimiter(ord(":")))
        return self._read_n(no_bytes)

    def _decode_dict(self) -> BencodeDict:
        # advance past the beginning of dict
        self._next()
        dct = {}
        prev_key = None
        while self._peek() != b"e":
            # dicts must have byte strings as keys
            if not chr(self._peek()[0]).isdigit():
                err_msg = f"""Dictionary keys must be bytestrings
                - instead of string length {self._peek()!s} was found"""
                raise ValueError(err_msg)
            key = self._decode_bytestr()
            if prev_key is not None and key <= prev_key:
                err_msg = f"""Keys are not in lexicographical order:
                {key!s} came after {prev_key!s}"""
                raise ValueError(err_msg)
            prev_key = key

            value = self.decode()
            dct[key] = value
        # advance past the end of dict
        self._next()
        return dct

    def _decode_list(self) -> BencodeList:
        # advance past the beginning of list
        self._next()
        lst = []
        while self._peek() != b"e":
            lst.append(self.decode())
        # advance past the end of list
        self._next()
        return lst

    def decode(self) -> Bencode:
        match self._peek():
            case b"i":
                return self._decode_int()
            case b"d":
                return self._decode_dict()
            case b"l":
                return self._decode_list()
            case c if c in b"0123456789":
                return self._decode_bytestr()
            case _:
                err_msg = "File is not formed correctly"
                raise ValueError(err_msg)


def decode_file(path: Path) -> Bencode:
    with path.open("rb") as file:
        file_bytes = file.read()
        return bdecode(file_bytes)


def bdecode(bytes_seq: bytes) -> Bencode:
    decoder = BencodeDecoder(bytes_seq)
    res = decoder.decode()
    if decoder.position != len(bytes_seq):
        err_msg = "File has unreachable data"
        raise ValueError(err_msg)
    return res
