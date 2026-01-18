import asyncio
from pathlib import Path

from bencoding import Torrent, decode_file
from bittorrent_client.tracker_manager import TrackerManager


async def main() -> None:
    file_path = Path("../debian.torrent")
    if not file_path.exists():
        print("Torrent file not found.")
        return

    content = decode_file(file_path)
    if not isinstance(content, dict):
        print("Invalid torrent file.")
        return

    try:
        torrent = Torrent.from_bencode(content)
    except Exception as e:
        print("Error: ", e)
    tracker_manager = TrackerManager(torrent)

    peers = await tracker_manager.get_all_peers()

    print("--- Peer List ---")
    for ip, port in peers:
        print(f"{ip}:{port}")

def start() -> None:
    asyncio.run(main())

if __name__ == "__main__":
    start()
