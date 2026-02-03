import asyncio
import logging
import random
import ssl
import urllib.parse
from collections.abc import Callable
from enum import Enum

from construct import ConstructError, Container

from bencoding import bdecode
from bittorrent_client.structs import (
    PeersList,
    UDPAnnounceReq,
    UDPAnnounceResp,
    UDPConnectReq,
    UDPConnectResp,
)
from bittorrent_client.torrent import Torrent


class UDPTrackerParameters:
    UDP_CONNECTION_ID = 0x41727101980
    UDP_TIMEOUT = 3
    UDP_CONN_RETRIES = 4


class UDPTrackerProtocol(asyncio.DatagramProtocol):
    def __init__(self) -> None:
        self.packets = asyncio.Queue()

    def datagram_received(self, data: bytes, addr: tuple) -> None:
        del addr
        self.packets.put_nowait(data)

    def error_received(self, exc: Exception) -> None:
        del exc


# we don't use auto, because we need to send the number corresponding to the event
# to the tracker
class Event(Enum):
    NONE = 0
    COMPLETED = 1
    STARTED = 2
    STOPPED = 3

    def __str__(self) -> str:
        match self:
            case self.STARTED:
                return "started"
            case self.COMPLETED:
                return "completed"
            case self.STOPPED:
                return "stopped"
            case self.NONE:
                return ""


class TrackerManager:
    def __init__(self, torrent: Torrent, peer_id: str) -> None:
        self.logger = logging.getLogger(__name__)
        self.torrent = torrent
        self.peer_id = peer_id
        self.left = torrent.info.length
        self.trackers = self.__get_tracker_urls()

    def __get_tracker_urls(self) -> list[str]:
        urls = set()

        if self.torrent.announce_list is not None:
            for group in self.torrent.announce_list:
                for url in group:
                    urls.add(url.decode("utf-8"))

        if self.torrent.announce is not None:
            urls.add(self.torrent.announce.decode("utf-8"))

        return [u for u in urls if u.startswith(("http", "udp"))]

    def __parse_compact_peers(self, peers_blob: bytes) -> list[tuple[str, int]]:
        try:
            parsed_data = PeersList.parse(peers_blob)
            if parsed_data is not None:
                return [(p.ip, p.port) for p in parsed_data]
            return []
        except ConstructError:
            self.logger.exception("Construct parsing error")
            return []

    # Some functions are better as unbroken monoliths
    async def __request_http_tracker(
        self,
        tracker_url: str,
        downloaded: int,
        left: int,
        uploaded: int,
        event: Event,
    ) -> list[tuple[str, int]]:
        self.logger.info("Querying: %s", tracker_url)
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
                "uploaded": uploaded,
                "downloaded": downloaded,
                "left": left,
                "compact": 1,
                "event": str(event),
            }

            query_string = urllib.parse.urlencode(params)
            full_path = f"{path}?{query_string}"

            try:
                reader, writer = await asyncio.wait_for(
                    asyncio.open_connection(host, port, ssl=ssl_ctx),
                    timeout=5.0,
                )
            except TimeoutError:
                self.logger.warning(
                    "Open connection to '%s' has timed out",
                    tracker_url,
                )
                return []
            except (OSError, ssl.SSLError) as e:
                self.logger.warning("Open connection to '%s' error: %s", tracker_url, e)
                return []

            request = (
                f"GET {full_path} HTTP/1.1\r\n"
                f"Host: {host}\r\n"
                f"Connection: close\r\n"
                f"User-Agent: PTorrent/1.0\r\n"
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
                except TimeoutError:
                    self.logger.warning(
                        "Read request from '%s' has timed out",
                        tracker_url,
                    )
                    break
                except (ConnectionResetError, ConnectionAbortedError, OSError) as e:
                    self.logger.warning(
                        "Read request from '%s' error: %s",
                        tracker_url,
                        e,
                    )
                    break

            writer.close()
            await writer.wait_closed()

            if b"\r\n\r\n" not in data:
                self.logger.warning(
                    "Incomplete HTTP response from tracker '%s'",
                    tracker_url,
                )
                return []

            header_end = data.index(b"\r\n\r\n") + 4
            body = data[header_end:]

            try:
                response_dict = bdecode(body)
            except ValueError as e:
                self.logger.warning(
                    "Bencode decoding response from tracker '%s' failed: %s",
                    tracker_url,
                    e,
                )
                return []

            if not isinstance(response_dict, dict):
                self.logger.warning("Bencode response from tracker is not dictionary")
                return []

            if b"failure reason" in response_dict:
                raw_reason = response_dict[b"failure reason"]
                if isinstance(raw_reason, bytes):
                    reason = raw_reason.decode(errors="replace")
                else:
                    reason = ""
                self.logger.warning("Tracker error (%s): %s", tracker_url, reason)
                return []

            if b"peers" in response_dict:
                raw_peers = response_dict[b"peers"]
                if isinstance(raw_peers, bytes):
                    return self.__parse_compact_peers(raw_peers)

            self.logger.warning(
                "Tracker response from '%s' has no peers or failure reason",
                tracker_url,
            )
            return []
        # last resort check, application can't crash
        except Exception:
            self.logger.exception(
                "Unexpected error for tracker '%s'",
                tracker_url,
            )
            return []

    # Some functions are better as unbroken monoliths
    async def __request_udp_tracker(
        self,
        url: str,
        downloaded: int,
        left: int,
        uploaded: int,
        event: Event,
    ) -> list[tuple[str, int]]:
        self.logger.info("Querying: %s", url)
        transport = None

        try:
            parsed = urllib.parse.urlparse(url)
            if not parsed.hostname or not parsed.port:
                return []

            loop = asyncio.get_running_loop()
            try:
                transport, protocol = await asyncio.wait_for(
                    loop.create_datagram_endpoint(
                        UDPTrackerProtocol,
                        remote_addr=(parsed.hostname, parsed.port),
                    ),
                    timeout=5.0,
                )
            except TimeoutError:
                self.logger.warning("UDP connection timeout for tracker '%s'", url)
                return []
            except (ConnectionRefusedError, OSError) as e:
                self.logger.warning("UDP connection error for tracker '%s': %s", url, e)
                return []

            tx_id = random.getrandbits(32)

            conn_req = UDPConnectReq.build(
                {
                    "conn_id": UDPTrackerParameters.UDP_CONNECTION_ID,
                    "action": 0,
                    "tx_id": tx_id,
                },
            )
            resp = await self.__retry_udp_request(
                url,
                transport,
                protocol,
                conn_req,
                UDPConnectResp.parse,
            )

            if resp is None:
                return []
            if resp.tx_id != tx_id:
                self.logger.warning(
                    "UDP connect error for tracker '%s': transaction ID mismatch",
                    url,
                )
                return []

            ann_req = UDPAnnounceReq.build(
                {
                    "conn_id": resp.conn_id,
                    "action": 1,
                    "tx_id": tx_id,
                    "info_hash": self.torrent.info_hash,
                    "peer_id": self.peer_id.encode(),
                    "downloaded": downloaded,
                    "left": left,
                    "uploaded": uploaded,
                    "event": event.value,
                    "ip": 0,
                    "key": random.getrandbits(32),
                    "num_want": -1,
                    "port": 6881,
                },
            )
            ann_resp = await self.__retry_udp_request(
                url,
                transport,
                protocol,
                ann_req,
                UDPAnnounceResp.parse,
            )

            if ann_resp is None:
                return []
            if ann_resp.tx_id != tx_id:
                self.logger.warning(
                    "UDP announce error for tracker '%s': transaction ID mismatch",
                    url,
                )
                return []

            return [(p.ip, p.port) for p in ann_resp.peers]
        # last resort check, application can't crash
        except Exception:
            self.logger.exception("Unexpected error for tracker '%s'", url)
            return []
        finally:
            if transport is not None:
                transport.close()

    async def __retry_udp_request(
        self,
        url: str,
        transport: asyncio.DatagramTransport,
        protocol: UDPTrackerProtocol,
        req: bytes,
        resp_parser: Callable,
    ) -> Container | None:
        for _ in range(UDPTrackerParameters.UDP_CONN_RETRIES):
            try:
                transport.sendto(req)
                return resp_parser(
                    await asyncio.wait_for(
                        protocol.packets.get(),
                        timeout=UDPTrackerParameters.UDP_TIMEOUT,
                    ),
                )
            except TimeoutError:
                self.logger.warning("UDP request to '%s' timed out, retrying", url)
                continue
            except ConstructError as e:
                self.logger.warning(
                    "UDP response parse error for tracker '%s': %s",
                    url,
                    e,
                )
                return None
        self.logger.warning("UDP request to '%s' failed after multiple retries", url)
        return None

    async def __request_single_tracker(
        self,
        url: str,
        downloaded: int,
        left: int,
        uploaded: int,
        event: Event,
    ) -> list[tuple[str, int]]:
        if url.startswith("udp://"):
            return await self.__request_udp_tracker(
                url,
                downloaded,
                left,
                uploaded,
                event,
            )
        return await self.__request_http_tracker(url, downloaded, left, uploaded, event)

    async def get_all_peers(
        self,
        downloaded: int,
        left: int,
        uploaded: int,
        event: Event,
    ) -> list[tuple[str, int]]:
        tasks = [
            self.__request_single_tracker(url, downloaded, left, uploaded, event)
            for url in self.trackers
        ]

        results = await asyncio.gather(*tasks)

        unique_peers: set[tuple[str, int]] = set()
        for peer_list in results:
            unique_peers.update(peer_list)

        return list(unique_peers)
