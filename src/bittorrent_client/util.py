import random


def generate_peer_id() -> str:
    return f"-PT0001-{random.randint(100000000000, 999999999999)}"
