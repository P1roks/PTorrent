from construct import (
    Adapter,
    Byte,
    Bytes,
    Const,
    Container,
    GreedyBytes,
    GreedyRange,
    If,
    Int8ub,
    Int16ub,
    Int32sb,
    Int32ub,
    Int64ub,
    ListContainer,
    Optional,
    Padding,
    Pass,
    Prefixed,
    Struct,
    Switch,
)
from construct.expr import this


class IpAddressAdapter(Adapter):
    def _decode(self, obj: ListContainer, context: Container, path: str) -> str:
        del context, path
        return ".".join(map(str, obj))

    def _encode(self, obj: str, context: Container, path: str) -> list[int]:
        del context, path
        return list(map(int, obj.split(".")))


IpAddress = IpAddressAdapter(Byte[4])

PeerStruct = Struct(
    "ip" / IpAddress,
    "port" / Int16ub,
)

PeersList = GreedyRange(PeerStruct)

UDPConnectReq = Struct(
    "conn_id" / Int64ub,
    "action" / Int32ub,
    "tx_id" / Int32ub,
)

UDPConnectResp = Struct(
    "action" / Int32ub,
    "tx_id" / Int32ub,
    "conn_id" / Int64ub,
)

UDPAnnounceReq = Struct(
    "conn_id" / Int64ub,
    "action" / Int32ub,
    "tx_id" / Int32ub,
    "info_hash" / Bytes(20),
    "peer_id" / Bytes(20),
    "downloaded" / Int64ub,
    "left" / Int64ub,
    "uploaded" / Int64ub,
    "event" / Int32ub,
    "ip" / Int32ub,
    "key" / Int32ub,
    "num_want" / Int32sb,
    "port" / Int16ub,
)

UDPAnnounceResp = Struct(
    "action" / Int32ub,
    "tx_id" / Int32ub,
    "interval" / Int32ub,
    "leechers" / Int32ub,
    "seeders" / Int32ub,
    "peers" / PeersList,
)

PeerHandshake = Struct(
    "length" / Const(19, Int8ub),
    "protocl string" / Const(b"BitTorrent protocol"),
    "reserved" / Padding(8),
    "info_hash" / Bytes(20),
    "peer_id" / Bytes(20),
)

RequestPayload = Struct(
    "index" / Int32ub,
    "begin" / Int32ub,
    "length" / Int32ub,
)

PiecePayload = Struct(
    "index" / Int32ub,
    "begin" / Int32ub,
    "block" / GreedyBytes,
)

PeerMessageBody = Struct(
    # if msg_id is empty, then the message is a Keep-alive
    "msg_id" / Optional(Int8ub),
    "payload"
    / If(
        this.msg_id is not None,
        Switch(
            this.msg_id,
            {
                # No payload - only a notifiaction to change the internal state
                0: "choke" / Pass,
                1: "unchoke" / Pass,
                2: "interested" / Pass,
                3: "uninterested" / Pass,
                # single number
                4: "have" / Int32ub,
                # binary blob signaling which pieces the peer already has
                # only send immediately after handshake
                5: "bitfield" / GreedyBytes,
                # used to request a block of data
                6: "request" / RequestPayload,
                # used to send a block of data (a subset of piece)
                7: "piece" / PiecePayload,
                # used to cancel block request
                8: "cancel" / RequestPayload,
            },
            default=GreedyBytes,
        ),  # default is needed because of various extensions
    ),
)

# Prefixed processes data of format: [len][data of length len]
PeerMessage = Prefixed(
    lengthfield=Int32ub,
    subcon=PeerMessageBody,
)
