import asyncio
import sys
from argparse import ArgumentParser
from pathlib import Path

from bencoding import decode_file
from bencoding.typedefs import BencodeDict
from bittorrent_client.torrent import to_torrent
from bittorrent_client.torrent_manager import TorrentManager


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
    parser.add_argument("--dir", type=Path, default=Path())
    parsed = parser.parse_args()

    try:
        torrent = to_torrent(handle_file(parser.parse_args().torrent_file))
    except (ValueError, TypeError) as err:
        print(f"ERROR: {err}")
        sys.exit(1)

    download_path = parsed.dir
    if not download_path.exists():
        print("Download path does not exist")
        sys.exit(1)

    torrent_manager = TorrentManager(torrent, download_path)
    await torrent_manager.start()


def start() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    start()
