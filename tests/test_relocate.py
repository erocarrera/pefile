import struct

import pytest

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


@pytest.mark.parametrize("from_file", [False, True])
def test_rebased_memory_image_does_not_change_the_object(tmp_path, from_file):
    data = bytearray(_create_pe(0x2000, 0x200))
    opt_offset = 64 + 4 + 20
    # One IMAGE_REL_BASED_HIGHLOW fix-up at RVA 0x1010.
    struct.pack_into("<II", data, opt_offset + 0x60 + 5 * 8, 0x1100, 12)
    struct.pack_into("<IIHH", data, 0x400 + 0x100, 0x1000, 12, (3 << 12) | 0x010, 0)
    struct.pack_into("<I", data, 0x410, 0x00401234)

    if from_file:
        path = tmp_path / "relocs.exe"
        path.write_bytes(data)
        pe = pefile.PE(str(path))
    else:
        pe = pefile.PE(data=bytes(data))
    plain = pe.get_memory_mapped_image()

    first = pe.get_memory_mapped_image(ImageBase=0x00410000)
    second = pe.get_memory_mapped_image(ImageBase=0x00410000)

    assert struct.unpack_from("<I", first, 0x1010)[0] == 0x00411234
    assert first == second
    assert pe.OPTIONAL_HEADER.ImageBase == 0x00400000
    assert pe.get_memory_mapped_image() == plain
    pe.close()
