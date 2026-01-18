import asyncio
import hashlib
import random
import ssl
import urllib.parse

from construct import Adapter, Byte, Container, GreedyRange, Int16ub, Struct
from construct.lib import ListContainer
from construct import (
    Adapter,
    Byte,
    Bytes,
    GreedyRange,
    Int16ub,
    Int32sb,
    Int32ub,
    Int64ub,
    Struct,
)

from bencoding import BencodeDict, bdecode, bencode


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
UDPConnectReq = Struct("conn_id" / Int64ub, "action" / Int32ub, "tx_id" / Int32ub)
UDPConnectResp = Struct("action" / Int32ub, "tx_id" / Int32ub, "conn_id" / Int64ub)
UDPAnnounceReq = Struct(
    "conn_id" / Int64ub, "action" / Int32ub, "tx_id" / Int32ub,
    "info_hash" / Bytes(20), "peer_id" / Bytes(20),
    "downloaded" / Int64ub, "left" / Int64ub, "uploaded" / Int64ub,
    "event" / Int32ub, "ip" / Int32ub, "key" / Int32ub,
    "num_want" / Int32sb, "port" / Int16ub,
)
UDPAnnounceResp = Struct(
    "action" / Int32ub, "tx_id" / Int32ub, "interval" / Int32ub,
    "leechers" / Int32ub, "seeders" / Int32ub, "peers" / PeersList,
)

class UDPTrackerProtocol(asyncio.DatagramProtocol):
    def __init__(self):
        self.packets = asyncio.Queue()
    def datagram_received(self, data, addr):
        self.packets.put_nowait(data)
    def error_received(self, exc): pass

class TrackerManager:
    def __init__(self, torrent_metadata: BencodeDict) -> None:
        self.torrent = torrent_metadata
        self.peer_id = self.__generate_peer_id()
        self.info_hash = hashlib.sha1(bencode(self.torrent[b"info"])).digest()
        self.left = self.__calculate_left_bytes()
        self.trackers = self.__get_tracker_urls()

    def __generate_peer_id(self) -> str:
        return f"-PT0001-{random.randint(100000000000, 999999999999)}"

    def __calculate_left_bytes(self) -> int:
        info = self.torrent[b"info"]
        # multiple file mode
        if b"files" in info:
            return sum(file[b"length"] for file in info[b"files"])
        # single file mode
        if b"length" in info:
            return info[b"length"]
        err_msg = "Invalid torrent info: 'length' or 'files' key missing"
        raise ValueError(err_msg)

    def __get_tracker_urls(self) -> list[str]:
        urls = set()

        if b"announce-list" in self.torrent:
            for tier in self.torrent[b"announce-list"]:
                for url_bytes in tier:
                    urls.add(url_bytes.decode("utf-8"))

        if b"announce" in self.torrent:
            urls.add(self.torrent[b"announce"].decode("utf-8"))

        return [u for u in urls if u.startswith(("http", "udp"))]

    @staticmethod
    def __parse_compact_peers(peers_blob: bytes) -> list[tuple[str, int]]:
        try:
            parsed_data = PeersList.parse(peers_blob)
            return [(p.ip, p.port) for p in parsed_data]
        except Exception as e:
            print(f"Construct parsing error: {e}")
            return []

    async def __request_http_tracker(self, tracker_url: str) -> list[tuple[str, int]]:
        print(f"Querying: {tracker_url}")
        try:
            parsed = urllib.parse.urlparse(tracker_url)
            scheme = parsed.scheme.lower()
            host = parsed.hostname
            path = parsed.path or "/"

            port = parsed.port or (443 if scheme == "https" else 80)

            ssl_ctx = ssl.create_default_context() if scheme == "https" else None

            params = {
                "info_hash": self.info_hash,
                "peer_id": self.peer_id,
                "port": 6881,
                "uploaded": 0,
                "downloaded": 0,
                "left": self.left,
                "compact": 1,
                "event": "started",
            }

            query_string = urllib.parse.urlencode(params)
            full_path = f"{path}?{query_string}"

            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port, ssl=ssl_ctx),
                    timeout=5.0,
                )
            except (TimeoutError, OSError, ssl.SSLError):
                return []

            request = (
                f"GET {full_path} HTTP/1.1\r\n"
                f"Host: {host}\r\n"
                f"Connection: close\r\n"
                f"User-Agent: MyBittorrentClient/1.0\r\n"
                f"\r\n"
            )

            writer.write(request.encode("utf-8"))
            await writer.drain()

            data = b""
            while True:
                try:
                    chunk = await asyncio.wait_for(reader.read(4096), timeout=5.0)
                    if not chunk:
                        break
                    data += chunk
                except Exception:
                    break

            writer.close()
            await writer.wait_closed()

            try:
                if b"\r\n\r\n" in data:
                    header_end = data.index(b"\r\n\r\n") + 4
                    body = data[header_end:]

                    response_dict = bdecode(body)

                    if b"failure reason" in response_dict:
                        failure_reason = response_dict[b"failure reason"].decode()
                        print(f"Tracker Error ({tracker_url}): {failure_reason}")
                        return []

                    if b"peers" in response_dict:
                        return self.__parse_compact_peers(response_dict[b"peers"])
            except Exception:
                pass

        except Exception as e:
            print(f"Unexpected error for {tracker_url}: {e}")

        return []

    async def __request_udp_tracker(self, url: str) -> list[tuple[str, int]]:
        print(f"Querying: {url}")

        parsed = urllib.parse.urlparse(url)
        if not parsed.hostname or not parsed.port: return []

        loop = asyncio.get_running_loop()
        try:
            transport, protocol = await asyncio.wait_for(
                loop.create_datagram_endpoint(UDPTrackerProtocol, remote_addr=(parsed.hostname, parsed.port)),
                timeout=5.0,
            )
        except: return []

        try:
            tx_id = random.getrandbits(32)
            # TODO: retry request if not successful
            transport.sendto(UDPConnectReq.build({"conn_id": 0x41727101980, "action": 0, "tx_id": tx_id}))
            resp = UDPConnectResp.parse(await asyncio.wait_for(protocol.packets.get(), timeout=5.0))

            # TODO: retry request if not successful
            transport.sendto(UDPAnnounceReq.build({
                "conn_id": resp.conn_id, "action": 1, "tx_id": tx_id,
                "info_hash": self.info_hash, "peer_id": self.peer_id.encode(),
                "downloaded": 0, "left": self.left, "uploaded": 0,
                "event": 2, "ip": 0, "key": random.getrandbits(32),
                "num_want": -1, "port": 6881,
            }))
            ann_resp = UDPAnnounceResp.parse(await asyncio.wait_for(protocol.packets.get(), timeout=5.0))
            return [(p.ip, p.port) for p in ann_resp.peers]
        except Exception:
            return []
        finally: transport.close()

    async def __request_single_tracker(self, url: str) -> list[tuple[str, int]]:
        if url.startswith("udp://"):
            return await self.__request_udp_tracker(url)
        return await self.__request_http_tracker(url)

    async def get_all_peers(self) -> list[tuple[str, int]]:
        tasks = [self.__request_single_tracker(url) for url in self.trackers]

        results = await asyncio.gather(*tasks)

        unique_peers: set[tuple[str, int]] = set()
        for peer_list in results:
            unique_peers.update(peer_list)

        return list(unique_peers)
