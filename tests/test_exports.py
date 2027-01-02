import pytest

import pefile
from tests import PE_32, PE_64

EXPECT_NAMES = [
    (1, "TST!"),
    (2, 'TST"'),
    (3, "TST#"),
    (4, "TST$"),
    (5, "TST%"),
    (6, "TST&"),
    (7, "TST'"),
    (8, "TST("),
    (9, "TST)"),
    (10, "TST*"),
    (11, "TST+"),
    (12, "TST,"),
    (13, "TST-"),
    (14, "TST."),
    (15, "TST/"),
    (16, "TST:"),
    (17, "TST<"),
    (18, "TST>"),
    (19, "TST?"),
    (20, "TST["),
    (21, "TST\\"),
    (22, "TST]"),
    (23, "TST^"),
    (24, "TST_"),
    (25, "TST`"),
    (26, "TST{"),
    (27, "TST|"),
    (28, "TST}"),
    (29, "TST~"),
]


class TestExports:
    def test_exports32(self):
        """Iterate all exports of the 32 bit binary, and validate that they are all accepted."""
        # Update all the symbol addresses to be __ImageBase+0x01
        for idx, _ in enumerate(EXPECT_NAMES):
            PE_32[0x218 + 4 * idx] = 0x01
        pe = pefile.PE(data=PE_32)

        exports = []
        for exp in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            name = exp.name.decode("utf-8") if exp.name else "-INVALID-"
            exports.append((exp.ordinal, name))

        assert exports == EXPECT_NAMES

    def test_rename_export_to_shorter_name(self):
        """A shorter replacement name must not keep the tail of the old one."""
        data = bytearray(PE_32)
        for idx in range(len(EXPECT_NAMES)):
            data[0x218 + 4 * idx] = 0x01
        pe = pefile.PE(data=data)
        pe.DIRECTORY_ENTRY_EXPORT.symbols[0].name = b"XY"

        pe = pefile.PE(data=pe.write())
        assert pe.DIRECTORY_ENTRY_EXPORT.symbols[0].name == b"XY"
        assert pe.DIRECTORY_ENTRY_EXPORT.symbols[1].name == b'TST"'

    def test_invalid_name_keeps_the_others(self):
        """An invalid name must not hide the names after it."""
        data = bytearray(PE_32)
        for idx in range(len(EXPECT_NAMES)):
            data[0x218 + 4 * idx] = 0x01
        data[data.index(b"TST%") + 3] = ord(" ")
        pe = pefile.PE(data=data)

        names = {exp.ordinal: exp.name for exp in pe.DIRECTORY_ENTRY_EXPORT.symbols}
        assert names == {ordinal: name.encode() if ordinal != 5 else None for ordinal, name in EXPECT_NAMES}

    def test_exports64(self):
        """Iterate all exports of the 64 bit binary, and validate that they are all accepted."""
        # Update all the symbol addresses to be __ImageBase+0x01
        for idx, _ in enumerate(EXPECT_NAMES):
            PE_64[0x228 + 4 * idx] = 0x01
        pe = pefile.PE(data=PE_64)

        exports = []
        for exp in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            name = exp.name.decode("utf-8") if exp.name else "-INVALID-"
            exports.append((exp.ordinal, name))

        assert exports == EXPECT_NAMES

    @pytest.mark.parametrize("base", [1, 5])
    def test_assign_export_ordinal(self, base):
        """The name ordinal table must be written without the export Base."""
        data = bytearray(PE_32)
        # Give each function its own address so that a moved name is visible
        for idx in range(len(EXPECT_NAMES)):
            data[0x218 + 4 * idx] = idx + 1
        pe = pefile.PE(data=data)
        pe.DIRECTORY_ENTRY_EXPORT.struct.Base = base
        pe = pefile.PE(data=pe.write())

        def exports(pe):
            return [(s.ordinal, s.name, s.address) for s in pe.DIRECTORY_ENTRY_EXPORT.symbols]

        before = exports(pe)
        assert before[0][:2] == (base, b"TST!")

        for symbol in pe.DIRECTORY_ENTRY_EXPORT.symbols:
            symbol.ordinal = symbol.ordinal
        assert exports(pefile.PE(data=pe.write())) == before

        # Point the first name at the function of the second one
        pe.DIRECTORY_ENTRY_EXPORT.symbols[0].ordinal = base + 1
        symbol = pefile.PE(data=pe.write()).DIRECTORY_ENTRY_EXPORT.symbols[0]
        assert (symbol.ordinal, symbol.name, symbol.address) == (base + 1, b"TST!", before[1][2])

    def test_assign_export_ordinal_after_base_change(self):
        """The setter must use the Base that write() puts into the file."""
        data = bytearray(PE_32)
        for idx in range(len(EXPECT_NAMES)):
            data[0x218 + 4 * idx] = idx + 1
        pe = pefile.PE(data=data)
        address = pe.DIRECTORY_ENTRY_EXPORT.symbols[1].address

        pe.DIRECTORY_ENTRY_EXPORT.struct.Base = 0
        pe.DIRECTORY_ENTRY_EXPORT.symbols[1].ordinal = 1

        symbol = pefile.PE(data=pe.write()).DIRECTORY_ENTRY_EXPORT.symbols[1]
        assert (symbol.ordinal, symbol.address) == (1, address)
