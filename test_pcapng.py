# SPDX-FileCopyrightText: Copyright 2026 GARDENA GmbH
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tests for the pcapng stream checks, on hand-built blocks rather than receiver output."""

import struct

import pytest

from pcapng import ENHANCED_PACKET_BLOCK, INTERFACE_DESCRIPTION_BLOCK, SECTION_HEADER_BLOCK, parse_stream

# only the block type matters to the order check
SHB = struct.pack("<II", SECTION_HEADER_BLOCK, 12) + struct.pack("<I", 12)
IDB = struct.pack("<II", INTERFACE_DESCRIPTION_BLOCK, 12) + struct.pack("<I", 12)


def epb(interface_id=0):
    """Return an enhanced packet block with an empty TAP header and no payload."""
    tap = struct.pack("<BBH", 0, 0, 4)
    body = struct.pack("<IIIII", interface_id, 0, 0, len(tap), len(tap)) + tap
    length = 8 + len(body) + 4
    return struct.pack("<II", ENHANCED_PACKET_BLOCK, length) + body + struct.pack("<I", length)


def test_a_well_ordered_stream_is_accepted():
    """Packets following an interface description in their section pass, across sections."""
    packets, counts = parse_stream([SHB, IDB, epb(), epb(), SHB, IDB, epb()])
    assert len(packets) == 3
    assert counts == {SECTION_HEADER_BLOCK: 2, INTERFACE_DESCRIPTION_BLOCK: 2}


@pytest.mark.parametrize("blocks", [
    [epb()],                    # no section at all
    [IDB, epb()],               # interface outside any section
    [SHB, epb()],               # no interface in the section
    [SHB, IDB, epb(1)],         # interface not described
    [SHB, IDB, SHB, epb()],     # a new section forgets the interfaces of the last one
])
def test_a_packet_without_its_interface_is_rejected(blocks):
    """A packet whose interface its section has not described must fail the check."""
    with pytest.raises(AssertionError):
        parse_stream(blocks)
