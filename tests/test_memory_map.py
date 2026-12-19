from __future__ import annotations

import pefile
from tests import _create_pe


def test_memory_mapped_image_includes_truncated_section():
    """A section whose SizeOfRawData overstates the file must still map.

    Only part of the section's raw data is present in the file (#381).
    The mapped image should contain the bytes that are there instead
    of skipping the section altogether.
    """
    raw_size = 0x200
    present = 0x100
    data = _create_pe(0x200, raw_size)
    pe = pefile.PE(data=data[: 0x400 + present])
    image = pe.get_memory_mapped_image()

    va = pe.sections[0].VirtualAddress
    assert image[va:va + present] == b"\xcc" * present
