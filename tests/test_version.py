import struct
from types import SimpleNamespace

import pefile
from tests import _create_pe


class TestVersion:
    def test_write_shorter_version_string_is_nul_padded(self):
        """A StringTable value set to something shorter must not leave the tail
        of the old value in the file, and must not touch what follows it.
        """

        def version_block(key, value=b"", value_length=0, children=b""):
            data = struct.pack("<HHH", 0, value_length, 1)
            data += key.encode("utf-16le") + b"\0\0"
            data += b"\0" * (-len(data) % 4) + value
            data += b"\0" * (-len(data) % 4) + children
            return struct.pack("<H", len(data)) + data[2:]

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
