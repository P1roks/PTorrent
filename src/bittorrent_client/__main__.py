import asyncio
from argparse import ArgumentParser
from pathlib import Path

from bencoding import decode_file
from bencoding.typedefs import BencodeDict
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

    torrent_manager = TorrentManager(parser.parse_args().torrent_file, Path("blob"))
    await torrent_manager.start()


def start() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    start()
