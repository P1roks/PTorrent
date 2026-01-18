from construct import (
    Adapter,
    Byte,
    Bytes,
    Container,
    GreedyRange,
    Int16ub,
    Int32sb,
    Int32ub,
    Int64ub,
    ListContainer,
    Struct,
)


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
