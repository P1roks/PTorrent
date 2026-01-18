import asyncio
import random
import ssl
import urllib.parse

from bencoding import BencodeDict, bdecode, bencode
from bencoding.torrent import MultiFile, SingleFile, Torrent
from bittorrent_client.structs import (
    PeersList,
    UDPAnnounceReq,
    UDPAnnounceResp,
    UDPConnectReq,
    UDPConnectResp,
)


class UDPTrackerProtocol(asyncio.DatagramProtocol):
    def __init__(self):
        self.packets = asyncio.Queue()

    def datagram_received(self, data, addr):
        self.packets.put_nowait(data)

    def error_received(self, exc): pass

class TrackerManager:
    def __init__(self, torrent: Torrent) -> None:
        self.torrent = torrent
        self.peer_id = self.__generate_peer_id()
        self.left = self.__calculate_left_bytes()
        self.trackers = self.__get_tracker_urls()

    def __generate_peer_id(self) -> str:
        return f"-PT0001-{random.randint(100000000000, 999999999999)}"

    def __calculate_left_bytes(self) -> int:
        info = self.torrent.info
        # single file mode
        if isinstance(info.file, SingleFile):
            return info.file.length
        # multiple file mode
        elif isinstance(info.file, list):
            return sum(file.length for file in info.file)

        err_msg = "Invalid torrent info: 'length' or 'files' key missing"
        raise ValueError(err_msg)

    def __get_tracker_urls(self) -> list[str]:
        urls = set()

        if self.torrent.announce_list != None:
            for group in self.torrent.announce_list:
                for url in group:
                    urls.add(url.decode("utf-8"))

        if self.torrent.announce != None:
            urls.add(self.torrent.announce.decode("utf-8"))

        return [u for u in urls if u.startswith(("http", "udp"))]

    @staticmethod
    def __parse_compact_peers(peers_blob: bytes) -> list[tuple[str, int]]:
        try:
            parsed_data = PeersList.parse(peers_blob)
            if parsed_data != None:
                return [(p.ip, p.port) for p in parsed_data]
            return []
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
                "info_hash": self.torrent.info_hash,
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
                loop.create_datagram_endpoint(
                    UDPTrackerProtocol, remote_addr=(parsed.hostname, parsed.port),
                ),
                timeout=5.0,
            )
        except:
            return []

        try:
            tx_id = random.getrandbits(32)
            # TODO: retry request if not successful
            transport.sendto(UDPConnectReq.build(
                {"conn_id": 0x41727101980, "action": 0, "tx_id": tx_id},
            ))
            resp = UDPConnectResp.parse(
                await asyncio.wait_for(protocol.packets.get(), timeout=5.0),
            )

            # TODO: retry request if not successful
            transport.sendto(UDPAnnounceReq.build({
                "conn_id": resp.conn_id, "action": 1, "tx_id": tx_id,
                "info_hash": self.torrent.info_hash, "peer_id": self.peer_id.encode(),
                "downloaded": 0, "left": self.left, "uploaded": 0,
                "event": 2, "ip": 0, "key": random.getrandbits(32),
                "num_want": -1, "port": 6881,
            }))
            ann_resp = UDPAnnounceResp.parse(
                await asyncio.wait_for(protocol.packets.get(), timeout=5.0),
            )
            return [(p.ip, p.port) for p in ann_resp.peers]
        except Exception:
            return []
        finally:
            transport.close()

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
