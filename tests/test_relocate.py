import struct

import pefile
from tests import _create_pe


def test_relocate_image_unreadable_target_and_dir64_wrap():
    """relocate_image() must not fail on relocation targets without file
    data, and 64-bit fix-ups wrap around like 32-bit ones do.
    """
    data = bytearray(_create_pe(0x2000, 0x200))
    opt_offset = 64 + 4 + 20
    # IMAGE_DIRECTORY_ENTRY_BASERELOC (index 5): one block at RVA 0x1100.
    struct.pack_into("<II", data, opt_offset + 0x60 + 5 * 8, 0x1100, 16)
    # Block for page 0x1000:
    #  - IMAGE_REL_BASED_DIR64 at 0x1000, a slot holding 0
    #  - IMAGE_REL_BASED_HIGHLOW at 0x1800, inside the section's
    #    VirtualSize but past its SizeOfRawData (no file data)
    #  - IMAGE_REL_BASED_HIGHLOW at 0x1010, a regular target
    struct.pack_into(
        "<IIHHHH", data, 0x400 + 0x100,
        0x1000, 16, (10 << 12) | 0x000, (3 << 12) | 0x800, (3 << 12) | 0x010, 0,
    )
    struct.pack_into("<Q", data, 0x400, 0)
    struct.pack_into("<I", data, 0x410, 0x00401234)

    pe = pefile.PE(data=bytes(data))
    pe.relocate_image(0x00010000)

    assert pe.get_qword_at_rva(0x1000) == (0x00010000 - 0x00400000) & 0xFFFFFFFFFFFFFFFF
    assert pe.get_dword_at_rva(0x1010) == 0x00011234
    assert "Relocation target at RVA 0x1800 can't be read" in pe.get_warnings()
    assert pe.OPTIONAL_HEADER.ImageBase == 0x00010000


def test_word_and_qword_reads_fetch_only_their_size():
    """relocate_image() reads every target, so a read must not copy the rest of
    the section.
    """
    pe = pefile.PE(data=_create_pe(0x2000, 0x2000))
    get_data = pe.get_data
    lengths = []

    def recording_get_data(*args):
        data = get_data(*args)
        lengths.append(len(data))
        return data

    pe.get_data = recording_get_data

    # _create_pe fills the section with 0xCC
    assert pe.get_word_at_rva(0x1000) == 0xCCCC
    assert pe.get_qword_at_rva(0x1000) == 0xCCCCCCCCCCCCCCCC
    assert lengths == [2, 8]

    # A read that crosses the end of the raw data
    assert pe.get_word_at_rva(0x2FFF) is None
    assert pe.get_qword_at_rva(0x2FFF) is None


def test_relocate_image_guard_rf_pointers():
    """Each Guard RF pointer of the load config is rebased exactly once."""
    data = bytearray(_create_pe(0x2000, 0x400))
    opt_offset = 64 + 4 + 20
    # IMAGE_DIRECTORY_ENTRY_BASERELOC (index 5) and LOAD_CONFIG (index 10)
    struct.pack_into("<II", data, opt_offset + 0x60 + 5 * 8, 0x1000, 12)
    struct.pack_into("<II", data, opt_offset + 0x60 + 10 * 8, 0x1100, 0x94)
    struct.pack_into("<IIHH", data, 0x400, 0x1000, 12, 0, 0)
    struct.pack_into("<I", data, 0x500, 0x94)  # load config Size
    struct.pack_into("<I", data, 0x500 + 0x84, 0x401000)  # FailureRoutinePointer
    struct.pack_into("<I", data, 0x500 + 0x90, 0x401004)  # VerifyStackPointerPointer

    pe = pefile.PE(data=bytes(data))
    pe.relocate_image(0x500000)

    load_config = pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct
    assert load_config.GuardRFFailureRoutineFunctionPointer == 0x501000
    assert load_config.GuardRFVerifyStackPointerFunctionPointer == 0x501004


def test_relocate_image_keeps_import_table():
    """The imports must still be there after writing a rebased image."""
    data = bytearray(_create_pe(0x1000, 0x400))
    opt_offset = 64 + 4 + 20
    # IMAGE_DIRECTORY_ENTRY_IMPORT (index 1) and BASERELOC (index 5)
    struct.pack_into("<II", data, opt_offset + 0x60 + 1 * 8, 0x1100, 40)
    struct.pack_into("<II", data, opt_offset + 0x60 + 5 * 8, 0x1000, 12)
    struct.pack_into("<IIHH", data, 0x400, 0x1000, 12, 0, 0)
    # Import descriptor, followed by the null one
    struct.pack_into("<10I", data, 0x500, 0x1140, 0, 0, 0x1180, 0x1160, *[0] * 5)
    # The lookup and address tables import a function by name and another by ordinal
    for table_offset in (0x540, 0x560):
        struct.pack_into("<III", data, table_offset, 0x1190, 0x80000007, 0)
    data[0x580:0x58A] = b"test.dll\0\0"
    data[0x590:0x598] = b"\0\0First\0"

    def get_imports(pe):
        return [
            (entry.dll, imp.name, imp.ordinal, imp.address)
            for entry in pe.DIRECTORY_ENTRY_IMPORT
            for imp in entry.imports
        ]

    pe = pefile.PE(data=bytes(data))
    assert get_imports(pe) == [
        (b"test.dll", b"First", None, 0x401160),
        (b"test.dll", None, 7, 0x401164),
    ]

    pe.relocate_image(0x500000)
    expected = [
        (b"test.dll", b"First", None, 0x501160),
        (b"test.dll", None, 7, 0x501164),
    ]
    assert get_imports(pe) == expected
    assert get_imports(pefile.PE(data=bytes(pe.write()))) == expected
