import asyncio


async def main() -> None:
    print("Hello world")

def start() -> None:
    asyncio.run(main())

if __name__ == "__main__":
    start()
