import asyncio
import logging
import sys
from argparse import ArgumentParser
from pathlib import Path

from construct import ConstructError

from bencoding import decode_file
from bencoding.typedefs import BencodeDict
from bittorrent_client.structs import PeerMessage
from bittorrent_client.torrent import to_torrent
from bittorrent_client.torrent_manager import TorrentManager
from bittorrent_client.tracker_manager import TrackerManager
from bittorrent_client.util import generate_peer_id


def handle_file(file: Path) -> BencodeDict:
    if not file.exists():
        err_msg = "Torrent file not found"
        raise ValueError(err_msg)

    content = decode_file(file)
    if not isinstance(content, dict):
        err_msg = "Invalid torrent file"
        raise TypeError(err_msg)

    return content


async def main() -> None:
    parser = ArgumentParser(prog="PTorrent")
    parser.add_argument("torrent_file", type=Path)

   # try:
   #     torrent = to_torrent(handle_file(parser.parse_args().torrent_file))
   # except (ValueError, TypeError) as err:
   #     print(f"ERROR: {err}")
   #     sys.exit(1)

    torrent_manager = TorrentManager(parser.parse_args().torrent_file, Path("blob"))
    await torrent_manager.start()

    #peer_id = generate_peer_id()

   # tracker_manager = TrackerManager(torrent, peer_id)

   # peers = await tracker_manager.get_all_peers()

   # print("--- Peer List ---")
   # for ip, port in peers:
   #     print(f"{ip}:{port}")

def start() -> None:
    asyncio.run(main())

if __name__ == "__main__":
    start()
