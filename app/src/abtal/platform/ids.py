"""Identifiers: UUIDv7 everywhere (time-ordered, so B-tree indexes stay compact).

Python 3.13 has no ``uuid.uuid7``; the ``uuid6`` package's version is monotonic within a
millisecond, so IDs created in sequence also sort in sequence.
"""

from uuid import UUID

import uuid6


def new_id() -> UUID:
    return uuid6.uuid7()
