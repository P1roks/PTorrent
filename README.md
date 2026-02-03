# PTorrent
## Opis projektu
Aplikacja jest prostym klientem BitTorrent umożliwiającym użytkownikowi pobieranie plików za pomocą technologii P2P. Aplikacja jest zgodna ze standardem, jednak nie implementuje rozszerzeń takich jak np. DHT.

## Instrukcja uruchomienia
1. Pobierz `uv` (https://docs.astral.sh/uv/getting-started/installation/)
2. `uv run bittorrent-client <plik.torrent>`
3. Po więcej opcji uruchom `uv run bittorrent client -h`

## Przykłady użycia
Aplikacja posiada prosty interfejs graficzny, prezentujący się następująco:

Po uruchomieniu:
`uv run bittorrent-clinet assets/big-buck-bunny.torrent`
![Aplikacja inicjalizuje się](./assets/app_init.png)
Po inicjalizacji następuje pobieranie:
![Aplikacja pobiera](./assets/app_downloading.png)
Gdy pobieranie zostanie ukończone, wskazane przez `big-buck-bunny.torrent` pliki zostaną zapisane do folderu w którym znajduje się obecnie użytkownik (albo do folderu wskazanego w opcji -d)

## Biblioteki
1. `asyncio` - została użyta w celu wydajnego pracowania z wieloma peerami jednocześnie, ponieważ pozwala na operacje asynchroniczne, bazując na mechanizmie event loop.
2. `construct` - została użyta zamiast biblioteki standardowej struct, aby kod bardziej przypominał specyfikację protokołu niż “magię” na bajtach. Pozwala ona w deklaratywny sposób definiować, to jak dane sekwencje bajtów mają zostać zinterpretowane.
3. `rich` - została użyta w celu stworzenia dynamicznego interfejsu użytkownika wyświetlającego informacje o procesie pobierania

## Wkład członków grupy

### Piotr Skóra:
- Konceptualizacja - pomysł i funkcjonalność
- Projektowanie architektury kodu
- Implementacja funkcjonalności:
	1. Łączenie i odbieranie danych od trackera (HTTP/UDP) (`tracker_manager.py`)
	2. Orkiestracja połączenia z peerami (`peers_manager.py`)
	3. Zarządzanie połączeniem do pojedynczego peera, odbieranie i wysyłanie informacji (`worker.py`)
	4. Zarządzanie procesem pobieranie i połączenie elementów kodu w działającą całość (`torrent_manager.py`)
	5. Definicja potrzebnych pól w bibliotece construct (`structs.py`)
- Integracja bibliotek zewnętrznych:
	1. `asyncio` - odbieranie danych od trackera, łączenie się do peerów, asynchroniczny proces pobierania
	2. `construct` - użycie struktur do parsowania i budowania pakietów wysyłanych przy użyciu asyncio
- Testy i debugowanie: dodanie zaawansowanego systemu loggingu w celu wykrycia bugów w skomplikowanym systemie z współzależnymi od siebie modułami
- Recenzja kodu drugiego członka grupy

### Piotr Jakóbczyk
- Konceptualizacja - pomysł i funkcjonalność
- Projektowanie architektury kodu
- Implementacja funkcjonalności:
	1. Stworzenie zaawansowanego parsera formatu bencode, który umożliwiał odczytanie danych zawartych w pliku `.torrent` (cały moduł bencoding)
	2. Stworzenie struktur pozwalających na łatwiejszą operację na sparsowanym pliku torrent (`torrent.py`)
	3. Zarządzanie procesem zapisu i odczytu z dysku w zoptymalizowany sposób (`io_manager.py`)
	4. Stworzenie warstwy, z którą użytkownik wchodzi w interakcję (parsowanie flag, konfiguracja loggingu, interfejs użytkownika) (`__main__.py`), a także stanu, z którego informacje pobiera interfejs użytkownika (`torrent_state.py`)
	5. Stworzenie interfejsu ułatwiającego zarządzanie pobieraniem poszczególnych części pliku (`pieces_handler.py`)
	6. Definicja potrzebnych pól w bibliotece construct (`structs.py`)
- Integracja bibliotek zewnętrznych:
	1. `asyncio` - asynchroniczny proces zapisywania/czytania z pliku, pozwalający na wykonanie nie wykonywanie operacji blokujących
	2. `rich` - stworzenie interfejsu graficznego, bazującego na obecnym stanie pobierania
- Recenzja kodu drugiego członka grupy
- Konfiguracja repozytorium i początkowa konfiguracja projektu (dodanie zależności i narzędi do uv, stworzenie szkieletu projektu)
