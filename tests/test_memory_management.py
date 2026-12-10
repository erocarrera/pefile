from __future__ import annotations

import gc
import struct
import sys
import weakref

import pefile
from tests import PE_32, _create_low_alignment_pe, _create_pe


def test_close_breaks_reference_cycles():
    """Issue #297: PE.close() must break reference cycles so PE instances
    are reclaimed immediately without relying on cyclic garbage collection.
    """
    # 1. PE with sections and exports
    export_data = bytearray(PE_32)
    for idx in range(29):
        export_data[0x218 + 4 * idx] = 0x01

    # 2. PE with named resource entry (UnicodeStringWrapperPostProcessor)
    rsrc_data = bytearray(_create_low_alignment_pe())
    # Set the type directory entry's NameIsString bit (bit 31) pointing to
    # a Pascal UTF-16LE string placed at offset 0x60 inside .rsrc (file 0x1c0).
    rsrc_file_off = 0x160
    struct.pack_into("<I", rsrc_data, rsrc_file_off + 16, 0x80000000 | 0x60)
    rsrc_data.extend(b"\x00" * max(0, (rsrc_file_off + 0x70) - len(rsrc_data)))
    name_u16 = "MYRES".encode("utf-16le")
    struct.pack_into("<H", rsrc_data, rsrc_file_off + 0x60, 5)
    rsrc_data[rsrc_file_off + 0x62 : rsrc_file_off + 0x62 + len(name_u16)] = name_u16
    # Update resource directory size and section sizes to cover the string.
    struct.pack_into("<I", rsrc_data, 0x40 + 4 + 20 + 0x60 + 2 * 8 + 4, 0x70)
    sec_off = 0x40 + 4 + 20 + 0xE0
    struct.pack_into("<I", rsrc_data, sec_off + 8, 0x70)
    struct.pack_into("<I", rsrc_data, sec_off + 16, 0x70)

    # 3. PE with imports
    imp_data = bytearray(_create_pe(0x300, 0x300))
    opt_off = 64 + 4 + 20
    struct.pack_into("<II", imp_data, opt_off + 0x60 + 8, 0x1000, 0x28)
    raw = 0x400
    # IMAGE_IMPORT_DESCRIPTOR: OriginalFirstThunk=0x1040, Name=0x1050, FirstThunk=0x1040
    struct.pack_into("<IIIII", imp_data, raw, 0x1040, 0, 0, 0x1050, 0x1040)
    struct.pack_into("<II", imp_data, raw + 0x40, 0x1060, 0)
    imp_data[raw + 0x50 : raw + 0x5C] = b"kernel32.dll"
    imp_data[raw + 0x60 : raw + 0x69] = b"\x00\x00Exit\x00"

    was_enabled = gc.isenabled()
    gc.disable()
    try:
        samples = (
            (bytes(export_data), "DIRECTORY_ENTRY_EXPORT"),
            (bytes(rsrc_data), "DIRECTORY_ENTRY_RESOURCE"),
            (bytes(imp_data), "DIRECTORY_ENTRY_IMPORT"),
        )
        for sample, expected_attr in samples:
            pe = pefile.PE(data=sample)
            assert hasattr(pe, expected_attr)
            if expected_attr == "DIRECTORY_ENTRY_RESOURCE":
                assert isinstance(
                    pe.DIRECTORY_ENTRY_RESOURCE.entries[0].name,
                    pefile.UnicodeStringWrapperPostProcessor,
                )
            wr = weakref.ref(pe)
            pe.close()
            if sys.implementation.name != "cpython":
                assert all(s.pe is None for s in getattr(pe, "sections", ()))
                assert all(
                    getattr(st, "pe", None) is None
                    for st in getattr(pe, "__structures__", ())
                )
                del pe
                gc.collect()
            else:
                del pe
            assert wr() is None
    finally:
        if was_enabled:
            gc.enable()
