# PTorrent

## Project Overview
PTorrent is a lightweight BitTorrent client designed for downloading files using P2P technology. While strictly adhering to the core BitTorrent protocol, it maintains simplicity by omitting extensions such as Distributed Hash Tables (DHT).

## Getting Started

### Prerequisites
1. Install `uv`: [Installation Guide](https://docs.astral.sh/uv/getting-started/installation/)

### Execution
To start downloading a torrent:
```bash
uv run bittorrent-client <file.torrent>
```

To view all available options:
```bash
uv run bittorrent-client -h
```

## Usage
The application features a modern Terminal Interface powered by `rich`.

### Initialization
Start the client with a torrent file:
```bash
uv run bittorrent-client assets/big-buck-bunny.torrent
```
![Application initializing](./assets/app_init.png)

### Downloading
Once connected, the download progress is displayed in real-time:
![Application downloading](./assets/app_downloading.png)

Upon completion, files referenced in the `.torrent` file are saved to the current working directory (or the directory specified by the `-d` flag).

## Key Libraries

- **`asyncio`**  
  Enables efficient, non-blocking I/O operations, allowing the client to handle multiple peer connections simultaneously via an event loop.

- **`construct`**  
  Used in place of the standard `struct` library to provide declarative binary parsing. This ensures the codebase mirrors the protocol specification clearly, avoiding obscure byte manipulation.

- **`rich`**  
  Powers the dynamic and visually appealing terminal interface, providing live feedback on the download status.
