"""Golden model for an 8N1 UART frame: what the line should look like."""


def frame(byte: int) -> list[int]:
    """Line level for each of the ten bit periods: start, data LSB first, stop."""
    if not 0 <= byte <= 0xFF:
        raise ValueError(f"not a byte: {byte}")
    return [0] + [(byte >> i) & 1 for i in range(8)] + [1]


def decode(levels: list[int]) -> int:
    """Byte carried by ten sampled line levels. Raises on a bad start or stop."""
    if len(levels) != 10 or levels[0] != 0 or levels[9] != 1:
        raise ValueError(f"not an 8N1 frame: {levels}")
    return sum(bit << i for i, bit in enumerate(levels[1:9]))
