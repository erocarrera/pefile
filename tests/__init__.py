"""Resources used by multiple test files."""
from __future__ import annotations

import re
import string
import struct
from binascii import unhexlify
from collections import Counter
from pathlib import Path

corpus = Path(__file__).resolve().parents[1] / "pefile-tests" / "tests"
REGRESSION_TESTS = corpus / "data"
POCS_TESTS = corpus / "corkami/pocs"
LIEF_TESTS = corpus / "lief-samples-PE"

# The lines of dump_info(): a header, the name of a structure and one of its fields
_DUMP_HEADER = re.compile(r"-{10}(.+?)(?: \d+)?-{10}")
_DUMP_STRUCTURE = re.compile(r" *\[(\w+)\]")
_DUMP_FIELD = re.compile(r" *0x([0-9A-F]+) +0x([0-9A-F]+) +(\w+): *(.*)")

# dump_info() prints these two keys of dump_dict() as a line, not as a header
_KEYS_PRINTED_AS_LINES = {"Flags", "DllCharacteristics"}


def _printed_value(key, value):
    """Format a field value of Structure.dump_dict() the way Structure.dump() prints it."""

    if isinstance(value, int):
        return f"{value:X}" if key.startswith("Signature_") else f"0x{value:X}"
    if key in {"TimeDateStamp", "dwTimeStamp"}:
        return value
    while value.endswith("\\x00"):
        value = value[:-4]
    if key.startswith("Signature"):
        value = re.sub(r"\\x([0-9a-f]{2})", lambda match: chr(int(match[1], 16)), value)
        return "".join(f"{ord(char):02X}" for char in value)
    return "".join(f"\\x{ord(char):02x}" if char in string.whitespace else char for char in value)


def _structure(name, fields):
    # The two dumps align a value differently, so its whitespace is left out
    return (name, *((key, file_offset, offset, "".join(value.split())) for key, file_offset, offset, value in fields))


def _dump_info_contents(dump_info):
    """Return the headers and the structures that dump_info() printed, each with its count."""

    headers = Counter()
    structures = Counter()
    name = None
    fields = []
    for line in [*dump_info.splitlines(), ""]:
        field = _DUMP_FIELD.fullmatch(line)
        if field and name:
            fields.append((field[3], int(field[1], 16), int(field[2], 16), field[4]))
            continue
        # A name in brackets is a structure when its fields follow it
        if fields:
            structures[_structure(name, fields)] += 1
        structure = _DUMP_STRUCTURE.fullmatch(line)
        name = structure[1] if structure else None
        fields = []
        header = _DUMP_HEADER.fullmatch(line)
        if header:
            headers[header[1]] += 1
    return headers, structures


def _dump_dict_structures(item, structures):
    if isinstance(item, dict):
        if "Structure" in item:
            fields = [
                (key, value["FileOffset"], value["Offset"], _printed_value(key, value["Value"]))
                for key, value in item.items()
                if isinstance(value, dict) and set(value) == {"FileOffset", "Offset", "Value"}
            ]
            structures[_structure(item["Structure"], fields)] += 1
        item = list(item.values())
    if isinstance(item, (list, tuple)):
        for value in item:
            _dump_dict_structures(value, structures)


def _dump_dict_contents(dump_dict):
    """Return the headers and the structures that dump_dict() holds, each with its count."""

    headers = Counter()
    for key, value in dump_dict.items():
        if key not in _KEYS_PRINTED_AS_LINES:
            # dump_info() prints a header for each version information
            headers[key] += len(value) if key == "Version Information" else 1
    structures = Counter()
    _dump_dict_structures(dump_dict, structures)
    return headers, structures


def dump_differences(dump_info, dump_dict):
    """Compare the output of dump_info() with the output of dump_dict().

    Both must have the same headers and the same structures, each the same number
    of times. A structure is the same when its name and the name, file offset,
    offset and value of each of its fields are.

    Where a header or a structure is, and the lines of dump_info() that are
    neither, are not compared.

    Return a line for each header or structure that only one of the two has.
    """

    info_headers, info_structures = _dump_info_contents(dump_info)
    dict_headers, dict_structures = _dump_dict_contents(dump_dict)
    return [
        f"only in {where}: {what} {item}"
        for where, what, items in (
            ("dump_info()", "header", info_headers - dict_headers),
            ("dump_dict()", "header", dict_headers - info_headers),
            ("dump_info()", "structure", info_structures - dict_structures),
            ("dump_dict()", "structure", dict_structures - info_structures),
        )
        for item in items.elements()
    ]


def _create_pe(virtual_size, size_of_raw_data):
    """Build a minimal PE32 with one section whose VirtualSize and SizeOfRawData differ.

    Reused by tests that need a synthetic PE with controlled section sizes.
    """

    dos_header = bytearray(64)
    dos_header[0:2] = b"MZ"
    dos_header[60:64] = struct.pack("<I", 64)

    file_header = (
        struct.pack("<H", 0x014C)  # Machine = I386
        + struct.pack("<H", 1)  # NumberOfSections
        + struct.pack("<I", 0)  # TimeDateStamp
        + struct.pack("<I", 0)  # PointerToSymbolTable
        + struct.pack("<I", 0)  # NumberOfSymbols
        + struct.pack("<H", 0xE0)  # SizeOfOptionalHeader
        + struct.pack("<H", 0x0102)  # Characteristics
    )

    section_alignment = 0x1000
    pointer_to_raw_data = 0x400  # section data starts at file offset 0x400
    va = 0x1000  # section virtual address
    size_of_image = va + max(virtual_size, size_of_raw_data)
    size_of_image = (size_of_image + section_alignment - 1) & ~(section_alignment - 1)

    opt_header = (
        struct.pack("<H", 0x010B)  # Magic PE32
        + struct.pack("<BB", 14, 0)  # LinkerVersion
        + struct.pack("<I", size_of_raw_data)  # SizeOfCode
        + struct.pack("<II", 0, 0)  # SizeOfInitializedData, SizeOfUninitializedData
        + struct.pack("<I", va)  # AddressOfEntryPoint
        + struct.pack("<II", va, 0)  # BaseOfCode, BaseOfData
        + struct.pack("<I", 0x400000)  # ImageBase
        + struct.pack("<II", section_alignment, 0x200)  # FileAlignment
        + struct.pack("<HHHHHH", 6, 0, 0, 0, 6, 0)  # OS/Image/Subsystem versions
        + struct.pack("<I", 0)  # Win32VersionValue
        + struct.pack("<I", size_of_image)  # SizeOfImage
        + struct.pack("<I", 0x200)  # SizeOfHeaders (headers rounded up to FileAlignment)
        + struct.pack("<I", 0)  # CheckSum
        + struct.pack("<H", 2)  # Subsystem GUI
        + struct.pack("<H", 0x8100)  # DllCharacteristics
        + struct.pack("<IIII", 0x100000, 0x1000, 0x100000, 0x1000)
        + struct.pack("<II", 0, 16)  # LoaderFlags, NumberOfRvaAndSizes
        + b"\x00" * 128  # DataDirectory (16 entries, all zero)
    )
    assert len(opt_header) == 0xE0

    section_header = (
        b".text\x00\x00\x00"  # Name
        + struct.pack("<I", virtual_size)  # VirtualSize
        + struct.pack("<I", va)  # VirtualAddress
        + struct.pack("<I", size_of_raw_data)  # SizeOfRawData
        + struct.pack("<I", pointer_to_raw_data)  # PointerToRawData
        + struct.pack("<IIHHI", 0, 0, 0, 0, 0x60000020)
        # PointerToRelocations, PointerToLinenumbers,
        # NumberOfRelocations, NumberOfLinenumbers, Characteristics
    )

    headers = (
        bytes(dos_header) + b"PE\x00\x00" + file_header + opt_header + section_header
    )
    headers = headers.ljust(pointer_to_raw_data, b"\x00")

    # Fill raw section data with a sentinel byte so leakage is obvious
    section_data = b"\xCC" * size_of_raw_data
    return bytes(headers) + section_data


def _create_low_alignment_pe(ptr_raw=0x160):
    """Minimal PE32 with SectionAlignment == FileAlignment == 0x10 and a single
    .rsrc section whose PointerToRawData (0x160) differs from its VirtualAddress
    (0x1a0), mirroring the resource-only DLL reported in issue #465.

    The section table ends at 0x160; a larger ptr_raw leaves zero padding
    between the section table and the section's raw data.
    """
    va = 0x1a0

    # resource tree, offsets relative to the start of .rsrc (RVA 0x1a0)
    res = b""
    res += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1)  # type dir, one id entry
    res += struct.pack("<II", 3, 0x80000000 | 0x18)  # type 3 -> name dir
    res += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1)  # name dir
    res += struct.pack("<II", 1, 0x80000000 | 0x30)  # name 1 -> lang dir
    res += struct.pack("<IIHHHH", 0, 0, 0, 0, 0, 1)  # lang dir
    res += struct.pack("<II", 0x409, 0x48)           # lang -> data entry
    res += struct.pack("<IIII", va + 0x58, 4, 0, 0)  # data entry
    res += b"TEST"

    dos = b"MZ" + b"\x00" * 0x3A + struct.pack("<I", 0x40)
    coff = struct.pack("<HHIIIHH", 0x14C, 1, 0, 0, 0, 0xE0, 0x2102)
    size_of_image = (va + len(res) + 0xF) & ~0xF
    opt = struct.pack("<HBBIIIIII", 0x10B, 0, 0, 0, 0, 0, 0, 0, 0)
    opt += struct.pack("<III", 0x400000, 0x10, 0x10)
    opt += struct.pack("<HHHHHH", 4, 0, 0, 0, 4, 0)
    opt += struct.pack("<I", 0)
    opt += struct.pack("<II", size_of_image, ptr_raw)
    opt += struct.pack("<IHH", 0, 2, 0)
    opt += struct.pack("<IIII", 0, 0, 0, 0)
    opt += struct.pack("<II", 0, 16)
    dirs = [(0, 0)] * 16
    dirs[2] = (va, len(res))  # resource directory
    for rva, sz in dirs:
        opt += struct.pack("<II", rva, sz)
    section = struct.pack(
        "<8sIIIIIIHHI", b".rsrc\x00\x00\x00", len(res), va, len(res), ptr_raw, 0, 0, 0, 0, 0x40000040
    )
    headers = dos + b"PE\x00\x00" + coff + opt + section
    return headers.ljust(ptr_raw, b"\x00") + res


PE_32 = data = bytearray(
    unhexlify(
        b"4D5A90000300000004000000FFFF0000B800000000000000400000000000000000000000000000000000000000000000000000000000000000000000"
        b"B00000000E1FBA0E00B409CD21B8014CCD21546869732070726F6772616D2063616E6E6F742062652072756E20696E20444F53206D6F64652E0D0D0A"
        b"2400000000000000AD723BDFE913558CE913558CE913558C1B64558DE813558C1B64578DE813558C52696368E913558C000000000000000050450000"
        b"4C0101009DE473630000000000000000E00002210B010E1E00000000800200000000000000000000D0010000D0010000000000101000000010000000"
        b"0600000000000000060000000000000050040000D00100000000000002004005000010000010000000001000001000000000000010000000F0010000"
        b"E801000000000000000000000000000000000000000000000000000000000000000000000000000000000000D00100001C0000000000000000000000"
        b"000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"000000002E7264617461000074020000D001000080020000D001000000000000000000000000000040000040000000009DE47363000000000D000000"
        b"54000000F0030000F00300000000000000000000FFFFFFFF000000003A030000010000001D0000001D000000180200008C0200000003000000000000"
        b"000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000450300004A030000"
        b"4F03000054030000590300005E03000063030000680300006D03000072030000770300007C03000081030000860300008B0300009003000095030000"
        b"9A0300009F030000A4030000A9030000AE030000B3030000B8030000BD030000C2030000C7030000CC030000D1030000000001000200030004000500"
        b"06000700080009000A000B000C000D000E000F0010001100120013001400150016001700180019001A001B001C007465737433322E646C6C00545354"
        b"2100545354220054535423005453542400545354250054535426005453542700545354280054535429005453542A005453542B005453542C00545354"
        b"2D005453542E005453542F005453543A005453543C005453543E005453543F005453545B005453545C005453545D005453545E005453545F00545354"
        b"60005453547B005453547C005453547D005453547E00000018000000008000800000000000000000000000000000000000000000D001000020000000"
        b"2E72646174610000F0010000E80100002E65646174610000D8030000180000002E726461746124766F6C746D64000000F0030000540000002E726461"
        b"7461247A7A7A646267000000000000000000000000000000"
    )
)

PE_64 = data = bytearray(
    unhexlify(
        b"4D5A90000300000004000000FFFF0000B800000000000000400000000000000000000000000000000000000000000000000000000000000000000000"
        b"B00000000E1FBA0E00B409CD21B8014CCD21546869732070726F6772616D2063616E6E6F742062652072756E20696E20444F53206D6F64652E0D0D0A"
        b"2400000000000000AD723BDFE913558CE913558CE913558C1B64558DE813558C1B64578DE813558C52696368E913558C000000000000000050450000"
        b"648601009DE473630000000000000000F00022200B020E1E00000000800200000000000000000000E001000000000080010000001000000010000000"
        b"0600000000000000060000000000000060040000E0010000000000000200600100001000000000000010000000000000000010000000000000100000"
        b"00000000000000001000000000020000E801000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"E00100001C00000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"00000000000000000000000000000000000000002E7264617461000074020000E001000080020000E001000000000000000000000000000040000040"
        b"000000009DE47363000000000D0000005400000000040000000400000000000000000000FFFFFFFF000000004A030000010000001D0000001D000000"
        b"280200009C02000010030000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000"
        b"0000000000000000550300005A0300005F03000064030000690300006E03000073030000780300007D03000082030000870300008C03000091030000"
        b"960300009B030000A0030000A5030000AA030000AF030000B4030000B9030000BE030000C3030000C8030000CD030000D2030000D7030000DC030000"
        b"E103000000000100020003000400050006000700080009000A000B000C000D000E000F0010001100120013001400150016001700180019001A001B00"
        b"1C007465737436342E646C6C005453542100545354220054535423005453542400545354250054535426005453542700545354280054535429005453"
        b"542A005453542B005453542C005453542D005453542E005453542F005453543A005453543C005453543E005453543F005453545B005453545C005453"
        b"545D005453545E005453545F0054535460005453547B005453547C005453547D005453547E0000001800000000800080000000000000000000000000"
        b"0000000000000000E0010000200000002E7264617461000000020000E80100002E65646174610000E8030000180000002E726461746124766F6C746D"
        b"6400000000040000540000002E7264617461247A7A7A646267000000000000000000000000000000"
    )
)


r"""
To generate the embedded files, run from a VS command prompt:
link /NOLOGO /SUBSYSTEM:WINDOWS /NOIMPLIB /NOEXP /ALIGN:0x10 /DEF:test.def /DLL /NOENTRY /MACHINE:X86 /OUT:test32.dll
link /NOLOGO /SUBSYSTEM:WINDOWS /NOIMPLIB /NOEXP /ALIGN:0x10 /DEF:test.def /DLL /NOENTRY /MACHINE:X64 /OUT:test64.dll

test.def:
EXPORTS
  TST!=__ImageBase
  TST"=__ImageBase
  TST#=__ImageBase
  TST$=__ImageBase
  TST%=__ImageBase
  TST&=__ImageBase
  TST'=__ImageBase
  TST(=__ImageBase
  TST)=__ImageBase
  TST*=__ImageBase
  TST+=__ImageBase
  TST,=__ImageBase
  TST-=__ImageBase
  TST.=__ImageBase
  TST/=__ImageBase
  TST:=__ImageBase
  TST<=__ImageBase
  TST>=__ImageBase
  TST?=__ImageBase
  TST[=__ImageBase
  TST\=__ImageBase
  TST]=__ImageBase
  TST^=__ImageBase
  TST_=__ImageBase
  TST`=__ImageBase
  TST{=__ImageBase
  TST|=__ImageBase
  TST}=__ImageBase
  TST~=__ImageBase

"""
