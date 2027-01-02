import struct
from types import SimpleNamespace

import pefile
from tests import _create_pe


def version_block(key, value=b"", value_length=0, children=b""):
    data = struct.pack("<HHH", 0, value_length, 1)
    data += key.encode("utf-16le") + b"\0\0"
    data += b"\0" * (-len(data) % 4) + value
    data += b"\0" * (-len(data) % 4) + children
    return struct.pack("<H", len(data)) + data[2:]


class TestVersion:
    def test_write_shorter_version_string_is_nul_padded(self):
        """A StringTable value set to something shorter must not leave the tail
        of the old value in the file, and must not touch what follows it.
        """

        # A non-ASCII value: 9 UTF-16 code units but 10 bytes in UTF-8.
        value = "Notepad \u00a9"
        string = version_block("FileDescription", value.encode("utf-16le") + b"\0\0", len(value) + 1)
        string_table = version_block("040904B0", children=string)
        fixed = struct.pack("<II", 0xFEEF04BD, 0x10000) + bytes(44)
        info = version_block(
            "VS_VERSION_INFO",
            fixed,
            len(fixed),
            children=version_block("StringFileInfo", children=string_table),
        )

        data = bytearray(_create_pe(0x1000, 0x1000))
        offset = 0xC00  # RVA 0x1800
        data[offset : offset + len(info)] = info
        data[offset + len(info) : offset + len(info) + 4] = b"KEEP"
        pe = pefile.PE(data=bytes(data))
        pe.parse_version_information(SimpleNamespace(OffsetToData=0x1800, Size=len(info)))
        entries = pe.FileInfo[0][0].StringTable[0]
        assert entries.entries_lengths[b"FileDescription"] == (15, 9)

        # Unmodified, nothing changes.
        assert bytes(pe.write()) == bytes(data)

        entries.entries[b"FileDescription"] = b"Hi"
        written = pe.write()
        value_offset = entries.entries_offsets[b"FileDescription"][1]
        assert written[value_offset : value_offset + 20] == b"H\0i\0" + bytes(16)
        assert written[offset + len(info) : offset + len(info) + 4] == b"KEEP"

    def test_all_languages_are_read(self):
        """Every StringTable and every Var is read, whichever of StringFileInfo
        and VarFileInfo comes first.
        """

        def string_table(lang, value):
            data = value.encode("utf-16le") + b"\0\0"
            string = version_block("ProductName", data, len(value) + 1)
            return version_block(lang, children=string)

        strings = version_block(
            "StringFileInfo",
            children=string_table("040904B0", "Notepad") + string_table("040704B0", "Editor"),
        )
        translations = version_block(
            "VarFileInfo",
            children=version_block("Translation", struct.pack("<HH", 0x409, 0x4B0), 4)
            + version_block("Translation", struct.pack("<HH", 0x407, 0x4B0), 4),
        )
        fixed = struct.pack("<II", 0xFEEF04BD, 0x10000) + bytes(44)

        for children in (strings + translations, translations + strings):
            info = version_block("VS_VERSION_INFO", fixed, len(fixed), children=children)
            data = bytearray(_create_pe(0x1000, 0x1000))
            data[0xC00 : 0xC00 + len(info)] = info  # RVA 0x1800
            pe = pefile.PE(data=bytes(data))
            pe.parse_version_information(SimpleNamespace(OffsetToData=0x1800, Size=len(info)))

            infos = {entry.Key: entry for entry in pe.FileInfo[0]}
            assert [(table.LangID, table.entries) for table in infos[b"StringFileInfo"].StringTable] == [
                (b"040904B0", {b"ProductName": b"Notepad"}),
                (b"040704B0", {b"ProductName": b"Editor"}),
            ]
            assert [var.entry for var in infos[b"VarFileInfo"].Var] == [
                {b"Translation": "0x0409 0x04b0"},
                {b"Translation": "0x0407 0x04b0"},
            ]

    def test_dump_dict_keeps_the_strings_of_every_language(self):
        """dump_dict() must list the strings of each StringTable, as dump_info()
        does, not only those of the last one.
        """

        def string_table(lang, value):
            data = value.encode("utf-16le") + b"\0\0"
            string = version_block("ProductName", data, len(value) + 1)
            return version_block(lang, children=string)

        strings = version_block(
            "StringFileInfo",
            children=string_table("040904B0", "Notepad") + string_table("040704B0", "Editor"),
        )
        fixed = struct.pack("<II", 0xFEEF04BD, 0x10000) + bytes(44)
        info = version_block("VS_VERSION_INFO", fixed, len(fixed), children=strings)
        data = bytearray(_create_pe(0x1000, 0x1000))
        data[0xC00 : 0xC00 + len(info)] = info  # RVA 0x1800
        pe = pefile.PE(data=bytes(data))
        pe.parse_version_information(SimpleNamespace(OffsetToData=0x1800, Size=len(info)))

        (version_info,) = pe.dump_dict()["Version Information"]
        file_info = version_info[-1]
        assert [item for item in file_info if "LangID" in item] == [
            {"LangID": b"040904B0", b"ProductName": b"Notepad"},
            {"LangID": b"040704B0", b"ProductName": b"Editor"},
        ]

    def test_unaligned_version_resource_rva(self):
        """Issue #289: Version resource padding is relative to the start of
        VS_VERSIONINFO, even when OffsetToData is not 4-byte aligned.
        """
        strings = version_block(
            "StringFileInfo",
            children=version_block(
                "000004b0",
                children=(
                    version_block("Comments", "Test".encode("utf-16le") + b"\0\0", 5)
                    + version_block("CompanyName", "Example".encode("utf-16le") + b"\0\0", 8)
                ),
            ),
        )
        translations = version_block(
            "VarFileInfo",
            children=version_block("Translation", struct.pack("<HH", 0x0000, 0x04B0), 4),
        )
        fixed = struct.pack("<II", 0xFEEF04BD, 0x10000) + bytes(44)
        info = version_block("VS_VERSION_INFO", fixed, len(fixed), children=translations + strings)

        for shift in (1, 2, 3):
            data = bytearray(_create_pe(0x1000, 0x1000))
            file_off = 0xC00 + shift
            rva = 0x1800 + shift
            data[file_off : file_off + len(info)] = info
            pe = pefile.PE(data=bytes(data))
            warnings_before = list(pe.get_warnings())
            pe.parse_version_information(SimpleNamespace(OffsetToData=rva, Size=len(info)))

            assert pe.get_warnings() == warnings_before
            assert pe.VS_FIXEDFILEINFO[0].Signature == 0xFEEF04BD
            infos = {entry.Key: entry for entry in pe.FileInfo[0]}
            assert [var.entry for var in infos[b"VarFileInfo"].Var] == [{b"Translation": "0x0000 0x04b0"}]
            assert infos[b"StringFileInfo"].StringTable[0].LangID == b"000004b0"
            assert infos[b"StringFileInfo"].StringTable[0].entries == {
                b"Comments": b"Test",
                b"CompanyName": b"Example",
            }
            assert bytes(pe.write()) == bytes(data)
            pe.close()
