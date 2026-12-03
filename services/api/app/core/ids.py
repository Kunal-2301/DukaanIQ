"""UUIDv7 generation (time-ordered, globally unique) so edge servers and offline POS devices can mint ids
without coordinating with the cloud. Python 3.13 has no stdlib uuid7, so we implement RFC 9562 §5.7."""

import os
import time
import uuid


def new_id() -> uuid.UUID:
    ts_ms = time.time_ns() // 1_000_000
    rand = int.from_bytes(os.urandom(10), "big")
    value = (ts_ms & 0xFFFFFFFFFFFF) << 80
    value |= 0x7 << 76  # version 7
    value |= ((rand >> 62) & 0xFFF) << 64  # 12 bits rand_a
    value |= 0b10 << 62  # RFC 4122 variant
    value |= rand & 0x3FFFFFFFFFFFFFFF  # 62 bits rand_b
    return uuid.UUID(int=value)
