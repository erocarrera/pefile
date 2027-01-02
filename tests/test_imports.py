import struct
from hashlib import md5

import pytest

import pefile
from tests import PE_32, PE_64, _create_pe


class TestImportRepetitionLimit:
    def parse_repeated_imports(self, data, count, **options):
        with pefile.PE(data=bytes(data), fast_load=True, **options) as pe:
            size = 4 if pe.PE_TYPE == pefile.OPTIONAL_HEADER_MAGIC_PE else 8
            rva = pe.sections[0].VirtualAddress
            address = rva + 400
            table_data = address.to_bytes(size, "little") * count + bytes(size)
            assert pe.set_bytes_at_rva(rva, table_data)
            assert pe.set_bytes_at_rva(address, b"\x00\x00repeated_import\x00")
            table = pe.get_import_table(rva)
            if table:
                assert all(entry.AddressOfData == address for entry in table)
            imports = pe.parse_imports(rva, rva, 0)
            assert len(imports) == len(table)
            if imports:
                assert all(entry.name == b"repeated_import" for entry in imports)
            return imports

    @pytest.mark.parametrize("data", [PE_32, PE_64], ids=["32-bit", "64-bit"])
    def test_default_limit(self, data):
        assert len(self.parse_repeated_imports(data, 15)) == 15
        assert self.parse_repeated_imports(data, 19) == []

    @pytest.mark.parametrize("data", [PE_32, PE_64], ids=["32-bit", "64-bit"])
    def test_higher_limit(self, data):
        assert len(self.parse_repeated_imports(data, 19, max_repeated_import_addresses=20)) == 19
        assert self.parse_repeated_imports(data, 21, max_repeated_import_addresses=20) == []

    @pytest.mark.parametrize("data", [PE_32, PE_64], ids=["32-bit", "64-bit"])
    def test_lower_limit(self, data):
        assert self.parse_repeated_imports(data, 4, max_repeated_import_addresses=2) == []

    @pytest.mark.parametrize("data", [PE_32, PE_64], ids=["32-bit", "64-bit"])
    def test_limit_is_per_instance(self, data):
        assert len(self.parse_repeated_imports(data, 19, max_repeated_import_addresses=20)) == 19
        assert self.parse_repeated_imports(data, 19) == []


class TestImportSymbolLimit:
    def test_each_import_counts_once_per_parse(self, monkeypatch):
        """Two DLLs with 3000 imports each are below MAX_IMPORT_SYMBOLS."""
        count = 3000
        # Imports by ordinal, then the null thunk.
        table = struct.pack(f"<{count}I4x", *range(0x80000001, 0x80000001 + count))
        # OriginalFirstThunk, TimeDateStamp, ForwarderChain, Name, FirstThunk
        descriptor = struct.pack("<IIIII", 0x2000, 0, 0, 0x1100, 0x6000)
        directory = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]
        with pefile.PE(data=_create_pe(0x10000, 0x10000), fast_load=True) as pe:
            assert pe.set_bytes_at_rva(0x1000, descriptor * 2 + bytes(20))
            assert pe.set_bytes_at_rva(0x1100, b"a.dll\x00")
            assert pe.set_bytes_at_rva(0x2000, table)  # Import Lookup Table
            assert pe.set_bytes_at_rva(0x6000, table)  # Import Address Table
            pe.OPTIONAL_HEADER.DATA_DIRECTORY[directory].VirtualAddress = 0x1000

            for _ in range(2):  # a second parse must not return fewer
                pe.parse_data_directories([directory])
                assert [len(dll.imports) for dll in pe.DIRECTORY_ENTRY_IMPORT] == [count, count]
            assert not pe.get_warnings()

            monkeypatch.setattr(pefile, "MAX_IMPORT_SYMBOLS", 4000)  # still a limit
            pe.parse_data_directories([directory])
            assert sum(len(dll.imports) for dll in pe.DIRECTORY_ENTRY_IMPORT) < 2 * count


class TestLongNames:
    def test_whole_names_and_unchanged_hashes(self):
        """cl.exe writes decorated names of up to 4095 characters."""
        name = b"?f@@" + b"A" * 4091
        rva = 0x1000  # the section starts at RVA 0x1000, file offset 0x400
        table = bytearray(0x200)
        # IMAGE_IMPORT_DESCRIPTOR followed by the null terminator
        struct.pack_into("<IIIII", table, 0, rva + 0x40, 0, 0, rva + 0x60, rva + 0x50)
        struct.pack_into("<I", table, 0x40, rva + 0x200)  # OriginalFirstThunk
        struct.pack_into("<I", table, 0x50, rva + 0x200)  # FirstThunk
        table[0x60:0x66] = b"a.dll\x00"
        # IMAGE_EXPORT_DIRECTORY with one function and one name, the imported one
        struct.pack_into("<12x7I", table, 0x80, rva + 0x60, 1, 1, 1, rva + 0xB0, rva + 0xB4, rva + 0xB8)
        struct.pack_into("<IIH", table, 0xB0, rva, rva + 0x202, 0)
        table += bytes(2) + name + b"\x00"  # Hint and name
        data = bytearray(_create_pe(0x2000, 0x2000))
        data[0x400 : 0x400 + len(table)] = table
        # The DataDirectory array starts at file offset 0xB8: exports, imports.
        struct.pack_into("<IIII", data, 0xB8, rva + 0x80, 40, rva, 40)

        with pefile.PE(data=bytes(data)) as pe:
            assert pe.DIRECTORY_ENTRY_IMPORT[0].imports[0].name == name
            assert pe.DIRECTORY_ENTRY_EXPORT.symbols[0].name == name
            hashed = name[:512].lower()
            assert pe.get_imphash() == md5(b"a." + hashed).hexdigest()
            assert pe.get_exphash() == md5(hashed).hexdigest()


class TestImportRename:
    @pytest.mark.parametrize("data", [PE_32, PE_64], ids=["32-bit", "64-bit"])
    def test_rename_import_to_shorter_name(self, data):
        """A shorter replacement name must not keep the tail of the old one."""
        with pefile.PE(data=bytes(data), fast_load=True) as pe:
            size = 4 if pe.PE_TYPE == pefile.OPTIONAL_HEADER_MAGIC_PE else 8
            rva = pe.sections[0].VirtualAddress
            address = rva + 400
            table_data = address.to_bytes(size, "little") + bytes(size)
            assert pe.set_bytes_at_rva(rva, table_data)
            # IMAGE_IMPORT_BY_NAME is a 2-byte Hint followed by the name.
            hint = bytes(2)
            assert pe.set_bytes_at_rva(address, hint + b"CreateFileW\x00")
            imports = pe.parse_imports(rva, rva, 0)
            assert imports[0].name == b"CreateFileW"

            imports[0].name = b"Sleep"
            assert pe.get_string_at_rva(address + len(hint)) == b"Sleep"


class TestBoundImports:
    def test_dump_dict_includes_forwarder_refs(self):
        """dump_dict() must list the forwarder references, as dump_info() does."""
        table_offset = 0x300  # bound imports are stored in the headers
        table = (
            struct.pack("<IHH", 1, 24, 1)  # KERNEL32.dll, one forwarder reference
            + struct.pack("<IHH", 2, 37, 0)  # NTDLL.dll
            + bytes(8)
            + b"KERNEL32.dll\x00NTDLL.dll\x00"
        )
        data = bytearray(_create_pe(0x1000, 0x1000))
        data[table_offset : table_offset + len(table)] = table
        directory = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_BOUND_IMPORT"]
        # The DataDirectory array starts at file offset 0xB8.
        struct.pack_into("<II", data, 0xB8 + directory * 8, table_offset, len(table))

        with pefile.PE(data=bytes(data)) as pe:
            assert "DLL: NTDLL.dll" in pe.dump_info()
            (descriptor,) = pe.dump_dict()["Bound imports"]

        assert descriptor["DLL"] == b"KERNEL32.dll"
        assert [ref["DLL"] for ref in descriptor["Forwarder refs"]] == [b"NTDLL.dll"]


class TestImportsDumpDict:
    @staticmethod
    def pe_with_import(thunk, dll=b"WS2_32.dll"):
        """Build a PE32 importing one symbol from ``dll`` through ``thunk``."""
        rva = 0x1000  # the section starts at RVA 0x1000, file offset 0x400
        table = bytearray(0x220)
        # IMAGE_IMPORT_DESCRIPTOR followed by the null terminator
        struct.pack_into("<IIIII", table, 0, rva + 0x100, 0, 0, rva + 0x200, rva + 0x180)
        struct.pack_into("<I", table, 0x100, thunk)  # OriginalFirstThunk
        struct.pack_into("<I", table, 0x180, thunk)  # FirstThunk
        table[0x200 : 0x200 + len(dll) + 1] = dll + b"\x00"
        data = bytearray(_create_pe(0x1000, 0x1000))
        data[0x400 : 0x400 + len(table)] = table
        directory = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_IMPORT"]
        # The DataDirectory array starts at file offset 0xB8.
        struct.pack_into("<II", data, 0xB8 + directory * 8, rva, 40)
        return bytes(data)

    def test_dump_dict_import_by_ordinal_with_name(self):
        """An ordinal import resolved through ordlookup keeps its name, as in dump_info()."""
        with pefile.PE(data=self.pe_with_import(0x80000000 | 23)) as pe:
            assert "WS2_32.dll.socket Ordinal[23] (Imported by Ordinal)" in pe.dump_info()
            ((_, symbol),) = pe.dump_dict()["Imported symbols"]

        assert symbol == {"DLL": b"WS2_32.dll", "Ordinal": 23, "Name": b"socket"}

    def test_dump_dict_import_by_ordinal_without_name(self):
        """An ordinal from a DLL that ordlookup does not cover has no Name key."""
        with pefile.PE(data=self.pe_with_import(0x80000000 | 7, dll=b"CUSTOM.dll")) as pe:
            assert "CUSTOM.dll Ordinal[7] (Imported by Ordinal)" in pe.dump_info()
            ((_, symbol),) = pe.dump_dict()["Imported symbols"]

        assert symbol == {"DLL": b"CUSTOM.dll", "Ordinal": 7}
