import asyncio
import logging
import sys
from argparse import ArgumentParser
from pathlib import Path

from rich.align import Align
from rich.console import Console, Group
from rich.live import Live
from rich.logging import RichHandler
from rich.padding import Padding
from rich.panel import Panel
from rich.progress import BarColumn, Progress, TextColumn
from rich.spinner import Spinner
from rich.table import Table
from rich.text import Text

from bencoding import decode_file
from bencoding.typedefs import BencodeDict
from bittorrent_client.torrent import to_torrent
from bittorrent_client.torrent_manager import TorrentManager
from bittorrent_client.torrent_state import TorrentState, TorrentStatus


def handle_file(file: Path) -> BencodeDict:
    if not file.exists():
        err_msg = "Torrent file not found"
        raise ValueError(err_msg)

    content = decode_file(file)
    if not isinstance(content, dict):
        err_msg = "Invalid torrent file"
        raise TypeError(err_msg)

    return content


def setup_logging(verbose: bool, log_file: Path | None) -> None:
    handlers: list[logging.Handler] = []

    console_handler = RichHandler(
        markup=True,
        level=logging.DEBUG if verbose else logging.CRITICAL,
    )
    handlers.append(console_handler)

    if log_file:
        file_handler = logging.FileHandler(log_file)
        file_handler.setLevel(logging.DEBUG)
        handlers.append(file_handler)

    logging.basicConfig(
        level=logging.DEBUG,
        handlers=handlers,
        datefmt="[%X]",
        force=True,
    )


def bytes_to_human(value_bytes: float) -> str:
    next_unit = 1000.0
    for unit in ("", "K", "M"):
        if abs(value_bytes) < next_unit:
            return f"{value_bytes:3.1f}{unit}B"
        value_bytes /= next_unit
    return f"{value_bytes:.1f}GB"


def generate_ui(state: TorrentState) -> Panel:
    state.update_downloaded_snapshot()

    if state.status == TorrentStatus.INITALIZING:
        spinner = Spinner("dots", text="Initializing...", style="yellow")
        return Panel(
            Align.center(spinner),
            title=f"[b]{state.name}[/b]",
            border_style="yellow",
            padding=(1, 2),
        )

    peers_info = Text(
        f"Peers: {state.connected_peers} ({state.total_peers})",
        style="bold orange",
    )

    progress_bar = Progress(
        TextColumn("0B", style="dim"),
        BarColumn(bar_width=None, complete_style="green", finished_style="green"),
        TextColumn(bytes_to_human(state.total_size), style="dim"),
        expand=True,
    )
    progress_bar.add_task(
        "download",
        total=state.total_size,
        completed=state.downloaded_bytes,
    )

    stats_grid = Table.grid(expand=True)
    stats_grid.add_column(justify="left", ratio=1)
    stats_grid.add_column(justify="center", ratio=1)
    stats_grid.add_column(justify="right", ratio=1)

    speed_text = f"{bytes_to_human(state.download_speed)}/s"
    percent_text = f"{state.completion_percentage:.1f}%"
    downloaded_text = f"{bytes_to_human(state.downloaded_bytes)}"

    stats_grid.add_row(
        Text(f"Speed: {speed_text}", style="blue"),
        Text(percent_text, style="bold white"),
        Text(f"Downloaded: {downloaded_text}", style="magenta"),
    )

    ui_group = Group(
        peers_info,
        Padding(progress_bar, (1, 0)),
        stats_grid,
    )

    return Panel(
        ui_group,
        title=f"[b]{state.name}[/b]",
        border_style="green",
        padding=(1, 2),
    )


async def main() -> None:
    parser = ArgumentParser(prog="PTorrent")
    parser.add_argument("torrent_file", type=Path)
    parser.add_argument(
        "-d",
        "--dir",
        type=Path,
        default=Path(),
        help="Path of the download dir",
    )
    parser.add_argument(
        "-v",
        "--verbose",
        action="store_true",
        help="Enable verbose logging",
    )
    parser.add_argument(
        "-l",
        "--log_file",
        type=Path,
        help="Path of a log file",
    )
    parsed = parser.parse_args()

    console = Console()
    setup_logging(parsed.verbose, parsed.log_file)

    try:
        torrent = to_torrent(handle_file(parsed.torrent_file))
    except (ValueError, TypeError) as err:
        console.print(f"ERROR: {err}")
        sys.exit(1)

    download_path = parsed.dir
    if not download_path.exists():
        console.print("Download path does not exist")
        sys.exit(1)

    torrent_manager = TorrentManager(torrent, download_path)
    torrent_manager.state.name = parsed.torrent_file.name

    if parsed.verbose:
        await torrent_manager.start()
    else:
        manager_task = asyncio.create_task(torrent_manager.start())

        with Live(
            generate_ui(torrent_manager.state),
            refresh_per_second=10,
            console=console,
            screen=True,
        ) as live:
            while not manager_task.done():
                live.update(generate_ui(torrent_manager.state))
                await asyncio.sleep(1)

            if manager_task.exception():
                console.print(
                    f"Error: {manager_task.exception()}",
                    style="bold red",
                )


def start() -> None:
    asyncio.run(main())


if __name__ == "__main__":
    start()
