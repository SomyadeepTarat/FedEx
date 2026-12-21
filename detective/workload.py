"""Repeatable window volume shared by the live generator and the offline traces."""
import random


def order_volume(seed: int, index: int, seconds: int) -> int:
    randomizer = random.Random(f"{seed}:{index}")
    return round(seconds * randomizer.uniform(3, 9))
