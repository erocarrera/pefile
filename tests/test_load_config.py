import struct

import pytest

import pefile
from tests import PE_32, PE_64

LOAD_CONFIG_RVA = 0x200
RELOCATIONS_RVA = 0x360

# Template, pointer format and offset of GuardMemcpyFunctionPointer. It is followed
# by UmaFunctionPointers, the last known field.
PE32 = (PE_32, "<I", 0xBC)
PE32_PLUS = (PE_64, "<Q", 0x138)
both_formats = pytest.mark.parametrize(
    ("template", "pointer", "memcpy_offset"), [PE32, PE32_PLUS], ids=["PE32", "PE32+"]
)


def create_pe(template, size):
    """Build a PE with a load config of the given Size, followed by 0xCC bytes."""
    data = bytearray(template)
    opt_offset = struct.unpack_from("<I", data, 0x3C)[0] + 24
    directories = opt_offset + (0x60 if template is PE_32 else 0x70)
    data[directories : directories + 16 * 8] = bytes(16 * 8)
    struct.pack_into("<II", data, directories + 10 * 8, LOAD_CONFIG_RVA, 0x40)

    # RVAs and file offsets are the same in the templates.
    data[LOAD_CONFIG_RVA:] = b"\xCC" * (len(data) - LOAD_CONFIG_RVA)
    struct.pack_into("<I", data, LOAD_CONFIG_RVA, size)
    return data, directories


@pytest.mark.parametrize(
    ("template", "size", "parsed_size"),
    [
        (PE_32, 0x48, 0x48),  # the case in the issue, the directory entry says 0x40
        (PE_32, 0x4A, 0x48),
        (PE_32, 0x8F, 0x8E),
        (PE_64, 0x60, 0x60),
        (PE_64, 0x64, 0x60),
        (PE_64, 0x99, 0x98),
    ],
)
def test_fields_beyond_size_are_not_parsed(template, size, parsed_size):
    """Only the fields entirely covered by Size are parsed.

    See https://github.com/erocarrera/pefile/issues/220
    """
    data, _ = create_pe(template, size)
    with pefile.PE(data=bytes(data)) as pe:
        assert pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct.sizeof() == parsed_size


def test_unreadable_size():
    """A Size that can't be read must add a warning instead of raising."""
    data, _ = create_pe(PE_32, 0x48)
    with pefile.PE(data=bytes(data)) as pe:
        assert pe.parse_directory_load_config(0x100000, 0x40) is None
        assert any("Invalid LOAD_CONFIG information" in warning for warning in pe.get_warnings())


@both_formats
@pytest.mark.parametrize("size", [0, 3, 0x1000])
def test_size_without_a_limit(template, pointer, memcpy_offset, size):
    """All the known fields are parsed if Size is 0 or larger than them."""
    data, _ = create_pe(template, size)
    with pefile.PE(data=bytes(data)) as pe:
        load_config = pe.DIRECTORY_ENTRY_LOAD_CONFIG.struct
        assert load_config.sizeof() == memcpy_offset + 2 * struct.calcsize(pointer)
        assert load_config.UmaFunctionPointers == struct.unpack(pointer, b"\xCC" * struct.calcsize(pointer))[0]


def relocate(template, pointer, size, offsets):
    """Relocate a load config with pointers at the given offsets, and write the file.

    Returns the distance from each pointer to the new image base.
    """
    data, directories = create_pe(template, size)
    with pefile.PE(data=bytes(data), fast_load=True) as pe:
        old_base = pe.OPTIONAL_HEADER.ImageBase
    new_base = old_base + 0x100000

    data[LOAD_CONFIG_RVA + 4 : RELOCATIONS_RVA] = bytes(RELOCATIONS_RVA - LOAD_CONFIG_RVA - 4)
    block_size = 8 + 2 * len(offsets)
    struct.pack_into("<II", data, directories + 5 * 8, RELOCATIONS_RVA, block_size)
    struct.pack_into("<II", data, RELOCATIONS_RVA, 0, block_size)
    relocation_type = 3 if template is PE_32 else 10  # HIGHLOW or DIR64
    for idx, offset in enumerate(offsets):
        field = LOAD_CONFIG_RVA + offset
        struct.pack_into(pointer, data, field, old_base + 0x210 + idx * 0x10)
        struct.pack_into("<H", data, RELOCATIONS_RVA + 8 + 2 * idx, relocation_type << 12 | field)

    with pefile.PE(data=bytes(data)) as pe:
        pe.relocate_image(new_base)
        written = pe.write()
    return [struct.unpack_from(pointer, written, LOAD_CONFIG_RVA + offset)[0] - new_base for offset in offsets]


@both_formats
def test_relocate_last_fields(template, pointer, memcpy_offset):
    """write() must not undo the relocation of GuardMemcpyFunctionPointer and UmaFunctionPointers."""
    uma_offset = memcpy_offset + struct.calcsize(pointer)
    size = uma_offset + struct.calcsize(pointer)
    assert relocate(template, pointer, size, [memcpy_offset, uma_offset]) == [0x210, 0x220]
