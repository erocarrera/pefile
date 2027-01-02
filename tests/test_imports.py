import struct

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


class TestOldDelayImports:
    def test_write_keeps_virtual_addresses(self):
        """Old delay imports are shown with RVAs, write() must keep their VAs."""
        va = 0x401000  # the section, at file offset 0x400
        data = bytearray(_create_pe(0x1000, 0x1000))
        directory = pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT"]
        # The DataDirectory array starts at file offset 0xB8.
        struct.pack_into("<II", data, 0xB8 + directory * 8, 0x1000, 0x40)
        data[0x400:0x600] = bytes(0x200)
        # grAttrs 0, then szName, phmod, pIAT, pINT, pBoundIAT, pUnloadIAT as VAs
        fields = (0, va + 0x100, va + 0x180, va + 0x80, va + 0xA0, 0, va + 0xC0, 0)
        struct.pack_into("<8I", data, 0x400, *fields)
        thunks = (va + 0x140, 0x80000007)
        struct.pack_into("<2I", data, 0x480, *thunks)
        struct.pack_into("<2I", data, 0x4A0, *thunks)
        data[0x500:0x509] = b"test.dll\x00"
        data[0x542:0x546] = b"Foo\x00"

        with pefile.PE(data=bytes(data)) as pe:
            (delay_import,) = pe.DIRECTORY_ENTRY_DELAY_IMPORT
            assert delay_import.struct.pINT == 0x10A0
            assert [imp.name for imp in delay_import.imports] == [b"Foo", None]
            assert pe.write() == data

            # Changed fields are still written.
            delay_import.struct.dwTimeStamp = 1
            delay_import.imports[1].ordinal = 9
            struct.pack_into("<I", data, 0x41C, 1)
            struct.pack_into("<I", data, 0x4A4, 0x80000009)
            assert pe.write() == data
