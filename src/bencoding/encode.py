from bencoding.typedefs import Bencode


def bencode(data: Bencode) -> bytes:
    match data:
        case int():
            return f"i{data}e".encode()
        case bytes():
            return f"{len(data)}:".encode() + data
        case list():
            return b"l" + b"".join(bencode(elem) for elem in data) + b"e"
        case dict():
            encoded_items = b"".join(
                bencode(k) + bencode(v)
                for k, v in sorted(data.items(), key=lambda v: v[0])
            )
            return b"d" + encoded_items + b"e"
