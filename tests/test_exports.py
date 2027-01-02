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

    def _forwarded_exports_only(self, forwarded_idx, *, num_names=None):
        data = bytearray(PE_32)
        for idx in range(len(EXPECT_NAMES)):
            data[0x218 + 4 * idx] = 0x01
        forwarder_rva = data.index(b"test32.dll\x00")
        data[forwarder_rva : forwarder_rva + 10] = b"NTDLL.Beep"
        offset = 0x218 + 4 * forwarded_idx
        data[offset : offset + 4] = forwarder_rva.to_bytes(4, "little")
        if num_names is not None:
            data[0x1F0 + 24 : 0x1F0 + 28] = num_names.to_bytes(4, "little")
        pe = pefile.PE(data=data, fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXPORT"]],
            forwarded_exports_only=True,
        )
        return pe.DIRECTORY_ENTRY_EXPORT.symbols

    def test_forwarded_exports_only(self):
        """forwarded_exports_only must skip non-forwarded exports."""
        symbols = self._forwarded_exports_only(0)
        assert [(s.ordinal, s.name, s.forwarder) for s in symbols] == [
            (1, b"TST!", b"NTDLL.Beep"),
        ]

    def test_forwarded_exports_only_unnamed(self):
        """forwarded_exports_only must still return a forwarded export without a name."""
        symbols = self._forwarded_exports_only(28, num_names=28)
        assert [(s.ordinal, s.name, s.forwarder) for s in symbols] == [
            (29, None, b"NTDLL.Beep"),
        ]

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
