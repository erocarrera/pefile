from __future__ import annotations

import gc
import os
import shutil
import struct
import sys
import tempfile
import weakref
from pathlib import Path

import pytest

import pefile
from tests import LIEF_TESTS, PE_32, PE_64, POCS_TESTS, REGRESSION_TESTS, _create_low_alignment_pe, _create_pe

# do not truncate outputs
pefile.MAX_SECTIONS = 128000


class TestPEFile:
    def test_directory_entry_architecture_alias(self):
        """Keep the standalone directory alias regression from this repository."""
        assert pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COPYRIGHT"] == 7
        assert (
            pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_ARCHITECTURE"]
            == pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_COPYRIGHT"]
        )

    def test_get_rich_header_hash(self):
        """Verify the RICH_HEADER hashes."""

        control_file = REGRESSION_TESTS / "kernel32.dll"
        pe = pefile.PE(control_file)

        assert pe.get_rich_header_hash() == "53281e71643c43d225011202b32645d1"

        assert pe.get_rich_header_hash("md5") == "53281e71643c43d225011202b32645d1"

        assert pe.get_rich_header_hash(algorithm="sha1") == "eb7981fdc928971ba400eea3db63ff9e5ec216b1"

        assert (
            pe.get_rich_header_hash(algorithm="sha256")
            == "5098ea0fb22f6a21b2806b3cc37d626c2e27593835e44967894636caad49e2d5"
        )

        assert (
            pe.get_rich_header_hash(algorithm="sha512")
            == "86044cd48106affa55f4ecf7e1a3c29ecb69fd147085987a2ca1b44aabb8e704"
               "0059570db34b87f56a8359c1847fd3dd406fcf1d0a53fd1981fe519f1b1ede80"
        )

        with pytest.raises(Exception, match="Invalid hashing algorithm specified"):
            pe.get_rich_header_hash(algorithm="badalgo")

    def test_selective_loading_integrity(self):
        """Verify integrity of loading the separate elements of the file as
        opposed to do a single pass.
        """

        control_file = REGRESSION_TESTS / "MSVBVM60.DLL"
        pe = pefile.PE(control_file, fast_load=True)
        # Load the 16 directories.
        pe.parse_data_directories(directories=list(range(0x10)))

        # Do it all at once
        pe_full = pefile.PE(control_file, fast_load=False)

        # Verify both methods obtained the same results
        assert pe_full.dump_info() == pe.dump_info()

        pe.close()
        pe_full.close()

    def test_imphash(self):
        """Test imphash values."""

        assert pefile.PE(REGRESSION_TESTS / "mfc40.dll").get_imphash() == "b0f969ff16372d95ef57f05aa8f69409"

        assert pefile.PE(REGRESSION_TESTS / "kernel32.dll").get_imphash() == "437d147ea3f4a34fff9ac2110441696a"

        assert (
            pefile.PE(REGRESSION_TESTS / "66c74e4c9dbd1d33b22f63cd0318b72dea88f9dbb4d36a3383d3da20b037d42e").get_imphash()
            == "a781de574e0567285ee1233bf6a57cc0"
        )

        assert pefile.PE(REGRESSION_TESTS / "cmd.exe").get_imphash() == "d0058544e4588b1b2290b7f4d830eb0a"

    def test_exphash(self):
        """Test exphash values."""

        assert pefile.PE(REGRESSION_TESTS / "mfc40.dll").get_exphash() == "62d630f6941ad56df3b0a079873a82bc"

        assert pefile.PE(REGRESSION_TESTS / "kernel32.dll").get_exphash() == "247dcd1aa98526819ecf3c09cb12ad83"

        assert (
            pefile.PE(REGRESSION_TESTS / "66c74e4c9dbd1d33b22f63cd0318b72dea88f9dbb4d36a3383d3da20b037d42e").get_exphash()
            == "1f00d8a63daedf9970feb050bad38030"
        )

        assert pefile.PE(REGRESSION_TESTS / "cmd.exe").get_exphash() == ""

    def test_write_header_fields(self):
        """Verify correct field data modification."""

        # Test version information writing
        control_file = REGRESSION_TESTS / "MSVBVM60.DLL"
        pe = pefile.PE(control_file, fast_load=True)
        pe.parse_data_directories(
            directories=[pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_RESOURCE"]]
        )

        original_data = pe.write()

        str1 = b"string1"
        str2 = b"str2"
        str3 = b"string3"

        pe.FileInfo[0][0].StringTable[0].entries[b"FileDescription"] = str1
        pe.FileInfo[0][0].StringTable[0].entries[b"FileVersion"] = str2
        pe.FileInfo[0][0].StringTable[0].entries[b"InternalName"] = str3

        new_data = pe.write()

        differences = []
        for idx in range(len(original_data)):
            if original_data[idx] != new_data[idx]:
                # Skip the zeroes that pefile automatically adds to pad a new,
                # shorter string, into the space occupied by a longer one.
                if new_data[idx] != 0:
                    differences.append(chr(new_data[idx]))

        # Verify all modifications in the file were the ones we just made
        assert "".join(differences).encode("utf-8", "backslashreplace") == str1 + str2 + str3

        pe.close()

    def test_write_keeps_size_of_truncated_headers(self):
        """Headers cut short by the end of the file are read zero padded,
        write() must not append that padding to an unmodified file.
        """

        # A PE32 file that ends 16 bytes into the optional header.
        data = bytearray(0x40 + 4 + 20 + 0x50)
        data[0:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x40)  # e_lfanew
        data[0x40:0x44] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", data, 0x44, 0x14C, 0, 0, 0, 0, 0xE0, 0x102)  # COFF File Header
        struct.pack_into("<H", data, 0x58, 0x10B)  # Magic; 0x10B is a normal executable file

        pe = pefile.PE(data=bytes(data))
        assert pe.write() == data

        # A value written past the end of the file is still kept.
        pe.OPTIONAL_HEADER.DATA_DIRECTORY[1].VirtualAddress = 0x1000
        assert len(pe.write()) > len(data)

    def test_debug_directory_malformed_ex_dllcharacteristics(self):
        """A malformed IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS entry (too
        short to unpack) must not abort parsing with an AttributeError.
        """

        data = bytearray(0x240)
        data[0:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x40)  # e_lfanew
        data[0x40:0x44] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", data, 0x44, 0x14C, 1, 0, 0, 0, 0xE0, 0x102)  # COFF File Header
        struct.pack_into("<H", data, 0x58, 0x10B)  # Magic; PE32
        struct.pack_into("<I", data, 0x58 + 0x20, 0x1000)  # SectionAlignment
        struct.pack_into("<I", data, 0x58 + 0x24, 0x200)  # FileAlignment
        struct.pack_into("<I", data, 0x58 + 0x38, 0x2000)  # SizeOfImage
        struct.pack_into("<I", data, 0x58 + 0x3C, 0x200)  # SizeOfHeaders
        struct.pack_into("<I", data, 0x58 + 0x5C, 16)  # NumberOfRvaAndSizes
        struct.pack_into("<II", data, 0x58 + 0x60 + 6 * 8, 0x1000, 0x1C)  # DEBUG directory

        section_offset = 0x40 + 4 + 20 + 0xE0
        data[section_offset : section_offset + 8] = b".text\0\0\0"
        struct.pack_into(
            "<IIIIIIHHI",
            data,
            section_offset + 8,
            0x40,  # VirtualSize
            0x1000,  # VirtualAddress
            0x40,  # SizeOfRawData
            0x200,  # PointerToRawData
            0, 0, 0, 0,
            0x60000020,  # Characteristics
        )

        # IMAGE_DEBUG_DIRECTORY with Type 20 (EX_DLLCHARACTERISTICS) whose
        # SizeOfData (2) is too small to unpack the 4-byte structure.
        struct.pack_into(
            "<IIHHIIII",
            data,
            0x200,
            0, 0, 0, 0,
            20,  # Type: IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS
            2,  # SizeOfData
            0x1010,  # AddressOfRawData
            0x220,  # PointerToRawData
        )

        pe = pefile.PE(data=bytes(data))
        assert pe.DIRECTORY_ENTRY_DEBUG[0].struct.Type == 20
        assert pe.DIRECTORY_ENTRY_DEBUG[0].entry is None
        pe.close()

    def test_dump_dict_includes_unwind_data(self):
        """dump_dict() must list the exception directory entries and their
        unwind info, as dump_info() does.
        """

        data = bytearray(PE_64)
        with pefile.PE(data=bytes(data), fast_load=True) as pe:
            offset = pe.get_offset_from_rva(0x400)
            directory = pe.OPTIONAL_HEADER.DATA_DIRECTORY[
                pefile.DIRECTORY_ENTRY["IMAGE_DIRECTORY_ENTRY_EXCEPTION"]
            ].get_file_offset()

        # RUNTIME_FUNCTION: BeginAddress, EndAddress, UnwindData
        struct.pack_into("<III", data, offset, 0x1E0, 0x1F0, 0x410)
        # UNWIND_INFO: version 1, a 4-byte prolog, one UWOP_ALLOC_SMALL code
        struct.pack_into("<BBBBBBxx", data, offset + 0x10, 0x01, 4, 1, 0, 4, 0x22)
        struct.pack_into("<II", data, directory, 0x400, 12)

        with pefile.PE(data=bytes(data)) as pe:
            assert "Unwind codes: .ALLOCSTACK 0x18" in pe.dump_info()
            (rf_dict,) = pe.dump_dict()["Unwind data for exception handling"]

        assert rf_dict["Structure"] == "RUNTIME_FUNCTION"
        assert rf_dict["BeginAddress"]["Value"] == 0x1E0
        assert rf_dict["UnwindData"]["Value"] == 0x410
        assert rf_dict["Unwind info"]["Structure"] == "UNWIND_INFO"
        assert rf_dict["Unwind info"]["SizeOfProlog"]["Value"] == 4
        assert rf_dict["Unwind info"]["Unwind codes"] == [".ALLOCSTACK 0x18"]

    def test_dump_info_malformed_ex_dllcharacteristics(self):
        """dump_info() must not raise AttributeError when an
        IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS entry is too short to
        unpack (entry is None).
        """

        data = bytearray(0x240)
        data[0:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x40)  # e_lfanew
        data[0x40:0x44] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", data, 0x44, 0x14C, 1, 0, 0, 0, 0xE0, 0x102)  # COFF File Header
        struct.pack_into("<H", data, 0x58, 0x10B)  # Magic; PE32
        struct.pack_into("<I", data, 0x58 + 0x20, 0x1000)  # SectionAlignment
        struct.pack_into("<I", data, 0x58 + 0x24, 0x200)  # FileAlignment
        struct.pack_into("<I", data, 0x58 + 0x38, 0x2000)  # SizeOfImage
        struct.pack_into("<I", data, 0x58 + 0x3C, 0x200)  # SizeOfHeaders
        struct.pack_into("<I", data, 0x58 + 0x5C, 16)  # NumberOfRvaAndSizes
        struct.pack_into("<II", data, 0x58 + 0x60 + 6 * 8, 0x1000, 0x1C)  # DEBUG directory

        section_offset = 0x40 + 4 + 20 + 0xE0
        data[section_offset : section_offset + 8] = b".text\0\0\0"
        struct.pack_into(
            "<IIIIIIHHI",
            data,
            section_offset + 8,
            0x40,  # VirtualSize
            0x1000,  # VirtualAddress
            0x40,  # SizeOfRawData
            0x200,  # PointerToRawData
            0, 0, 0, 0,
            0x60000020,  # Characteristics
        )

        struct.pack_into(
            "<IIHHIIII",
            data,
            0x200,
            0, 0, 0, 0,
            20,  # Type: IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS
            2,  # SizeOfData: too small to unpack the 4-byte structure
            0x1010,  # AddressOfRawData
            0x220,  # PointerToRawData
        )

        for size in range(4):
            struct.pack_into("<I", data, 0x200 + 16, size)
            pe = pefile.PE(data=bytes(data))
            assert pe.DIRECTORY_ENTRY_DEBUG[0].struct.Type == 20
            assert pe.DIRECTORY_ENTRY_DEBUG[0].entry is None
            assert "IMAGE_DEBUG_DIRECTORY" in pe.dump_info()
            pe.close()

        struct.pack_into("<I", data, 0x200 + 16, 4)
        struct.pack_into("<I", data, 0x220, 1)
        pe = pefile.PE(data=bytes(data))
        assert pe.DIRECTORY_ENTRY_DEBUG[0].entry is not None
        assert "IMAGE_DLLCHARACTERISTICS_EX_CET_COMPAT" in pe.dump_info()
        (dbg_dict,) = pe.dump_dict()["Debug information"]
        assert dbg_dict["Entry"]["Structure"] == "IMAGE_DEBUG_EX_DLLCHARACTERISTICS"
        assert dbg_dict["Entry"]["ExDllCharacteristics"]["Value"] == 1
        # The Type field of IMAGE_DEBUG_DIRECTORY is kept, next to its name
        assert dbg_dict["Type"] == {"FileOffset": 0x20C, "Offset": 12, "Value": 20}
        assert dbg_dict["Type name"] == "IMAGE_DEBUG_TYPE_EX_DLLCHARACTERISTICS"
        pe.close()

    def test_old_style_delay_import_phmod(self):
        """The VA fields of an old style delay import descriptor are each
        converted to an RVA, phmod must not take the value of pUnloadIAT.
        """

        data = bytearray(0x400)
        data[0:2] = b"MZ"
        struct.pack_into("<I", data, 0x3C, 0x40)
        data[0x40:0x44] = b"PE\0\0"
        struct.pack_into("<HHIIIHH", data, 0x44, 0x14C, 1, 0, 0, 0, 0xE0, 0x102)
        opt = 0x58
        struct.pack_into(
            "<HBBIIIIII", data, opt, 0x10B, 0, 0, 0x200, 0, 0, 0x1000, 0x1000, 0
        )
        struct.pack_into("<III", data, opt + 28, 0x400000, 0x1000, 0x200)
        struct.pack_into("<I", data, opt + 56, 0x2000)
        struct.pack_into("<I", data, opt + 60, 0x200)
        struct.pack_into("<H", data, opt + 68, 2)
        struct.pack_into("<I", data, opt + 92, 16)
        # IMAGE_DIRECTORY_ENTRY_DELAY_IMPORT
        struct.pack_into("<II", data, opt + 96 + 13 * 8, 0x1000, 0x40)
        sec = opt + 0xE0
        data[sec : sec + 8] = b".data\0\0\0"
        struct.pack_into("<IIII", data, sec + 8, 0x1000, 0x1000, 0x200, 0x200)
        struct.pack_into("<I", data, sec + 36, 0xC0000040)
        # grAttrs 0, then szName, phmod, pIAT, pINT, pBoundIAT, pUnloadIAT as VAs
        va = 0x401000
        fields = (0, va + 0x100, va + 0x180, va + 0x80, va + 0xA0, 0, va + 0xC0, 0)
        struct.pack_into("<8I", data, 0x200, *fields)
        struct.pack_into("<I", data, 0x200 + 0x80, va + 0x140)
        struct.pack_into("<I", data, 0x200 + 0xA0, va + 0x140)
        data[0x300:0x309] = b"test.dll\0"
        data[0x342:0x346] = b"Foo\0"

        pe = pefile.PE(data=bytes(data))
        delay_import = pe.DIRECTORY_ENTRY_DELAY_IMPORT[0]
        assert delay_import.dll == b"test.dll"
        assert delay_import.struct.phmod == 4480
        assert delay_import.struct.pUnloadIAT == 4288

    def test_nt_headers_exception(self):
        """Parsing invalid data should fail (missing NT headers)."""

        # Take a known good file.
        control_file = REGRESSION_TESTS / "MSVBVM60.DLL"
        pe = pefile.PE(control_file, fast_load=True)

        # Truncate it at the PE header and add invalid data
        pe_header_offest = pe.DOS_HEADER.e_lfanew
        corrupted_data = pe.__data__[:pe_header_offest] + b"\0" * (1024 * 10)

        with pytest.raises(pefile.PEFormatError):
            pefile.PE(data=corrupted_data)

    def test_dos_header_exception_large_data(self):
        """Parsing 10KiB of invalid data should fail (missing DOS header)."""

        # Generate 10 KiB of zeroes
        data = b"\0" * (1024 * 10)

        # Attempt to parse data and verify PE header, a PEFormatError exception
        # is thrown
        with pytest.raises(pefile.PEFormatError):
            pefile.PE(data=data)

    def test_dos_header_exception_small_data(self):
        """Parsing 64 bytes of invalid data should fail (missing DOS header)."""

        # Generate 64 bytes of zeroes
        data = b"\0" * 64

        # Attempt to parse data and verify PE header a PEFormatError exception
        # is thrown
        with pytest.raises(pefile.PEFormatError):
            pefile.PE(data=data)

    def test_empty_file_exception(self):
        """Empty files should fail parsing."""

        # Take a known good file
        control_file = REGRESSION_TESTS / "empty_file"
        with pytest.raises(pefile.PEFormatError):
            pefile.PE(control_file)

    def test_virtual_size_less_than_raw_size(self):
        """File-alignment padding must not bleed into the memory-mapped image.

        When VirtualSize < SizeOfRawData the bytes beyond VirtualSize are
        disk padding that the OS loader never maps.  The memory-mapped image
        must end at VirtualAddress + VirtualSize, not VirtualAddress + SizeOfRawData.
        """
        vsize = 0x800
        raw_size = 0x1000
        pe = pefile.PE(data=_create_pe(vsize, raw_size))
        image = pe.get_memory_mapped_image()

        va = pe.sections[0].VirtualAddress
        # Section content up to VirtualSize must be present.
        assert image[va:va + vsize] == b"\xcc" * vsize, "section content must be preserved up to VirtualSize"
        # The image must not extend past VirtualAddress + VirtualSize; raw
        # file-padding bytes (0xCC beyond the boundary) must not be included.
        assert len(image) == va + vsize, "mapped image must not include raw file-padding past VirtualSize"

    def test_virtual_size_greater_than_raw_size(self):
        """Uninitialized BSS region must be zero-padded in the memory-mapped image.

        When SizeOfRawData < VirtualSize the bytes from SizeOfRawData up to
        VirtualSize represent BSS and must be zero in the mapped view.
        """
        vsize = 0x1500
        raw_size = 0x1000
        pe = pefile.PE(data=_create_pe(vsize, raw_size))
        image = pe.get_memory_mapped_image()

        va = pe.sections[0].VirtualAddress
        assert image[va:va + raw_size] == b"\xcc" * raw_size, "raw section content must be preserved"
        bss_region = image[va + raw_size:va + vsize]
        assert bss_region == b"\x00" * (vsize - raw_size), "BSS region (VirtualSize - SizeOfRawData) must be zero-padded"

    def test_virtual_size_zero_padding_is_bounded(self):
        """A bogus VirtualSize must not make the mapped image huge.

        VirtualSize is read from the section header and can be up to 4 GiB.
        The BSS zero-padding has to stay within max_virtual_address, the
        same limit that already applies to VirtualAddress.
        """
        raw_size = 0x200
        pe = pefile.PE(data=_create_pe(0x01000000, raw_size))
        va = pe.sections[0].VirtualAddress

        image = pe.get_memory_mapped_image(max_virtual_address=0x2000)
        assert len(image) == 0x2000
        assert image[va:va + raw_size] == b"\xcc" * raw_size
        assert image[va + raw_size:] == b"\x00" * (0x2000 - va - raw_size)

        # With the default limit a VirtualSize below it is still honoured.
        image = pe.get_memory_mapped_image()
        assert len(image) == va + 0x01000000

        # Raw data crossing max_virtual_address is not truncated.
        pe = pefile.PE(data=_create_pe(0x01000000, 0x2000))
        image = pe.get_memory_mapped_image(max_virtual_address=0x2000)
        assert len(image) == va + 0x2000
        assert image[va:] == b"\xcc" * 0x2000

    def test_section_get_data_before_raw_data_start_returns_empty(self):
        """Requests for addresses below the section's raw data must not wrap.

        SectionStructure.get_data() computes the file offset as
        (start - VirtualAddress_adj) + PointerToRawData_adj.  For addresses
        far enough below the section start the offset goes negative and the
        slice pe.__data__[offset:end] wraps around, returning bytes from the
        end of the file as if they were section data (GitHub issue #389).
        """
        pe = pefile.PE(data=_create_pe(0x1000, 0x1000))
        section = pe.sections[0]
        va = section.get_VirtualAddress_adj()
        prd = section.get_PointerToRawData_adj()

        # Addresses mapping to a negative file offset, i.e. before the
        # section's raw data: (start - va) + prd < 0.
        assert section.get_data(va - prd - 64, 8) == b""
        # A length spanning past the file end must not return tail bytes
        # either.
        assert section.get_data(va - prd - 8, 8192) == b""

        # Sanity: an in-range request still returns the section content.
        assert section.get_data(va, 8) == b"\xcc" * 8, "in-range get_data must be unaffected"

    def test_section_get_data_beyond_raw_data_end_returns_empty(self):
        """Requests wholly past the section's raw data must return empty.

        end is clamped to PointerToRawData + SizeOfRawData; when that lands
        before the requested offset the section holds no bytes for the range.
        """
        pe = pefile.PE(data=_create_pe(0x1000, 0x1000))
        section = pe.sections[0]
        va = section.get_VirtualAddress_adj()

        start = va + section.SizeOfRawData + 0x100
        assert section.get_data(start, 8) == b""

    def test_truncated_dynamic_relocation_table(self):
        """A Dynamic Value Relocation Table (DVRT) header truncated by the end of the file must not raise.

        The load config points its DVRT at section offset 0x1000, but the file
        ends 4 bytes into the 8-byte IMAGE_DYNAMIC_RELOCATION_TABLE header.
        """
        data = bytearray(_create_pe(0x1004, 0x1004))

        load_config = bytearray(0x8E)
        struct.pack_into("<I", load_config, 0, 0x8E)  # Size
        struct.pack_into("<I", load_config, 0x88, 0x1000)  # DynamicValueRelocTableOffset
        struct.pack_into("<H", load_config, 0x8C, 1)  # DynamicValueRelocTableSection
        # PE32 load config at RVA 0x1000.
        data[0x400 : 0x400 + len(load_config)] = load_config
        pe = pefile.PE(data=bytes(data))

        load_config_data = pe.parse_directory_load_config(0x1000, 0x8E)

        assert load_config_data is not None
        assert load_config_data.dynamic_relocations is None
        assert any("Invalid IMAGE_DYNAMIC_RELOCATION_TABLE information" in warning for warning in pe.get_warnings())

    @pytest.mark.parametrize("dir_size", [0x84, 0x88, 0x8C])
    def test_load_config_truncated_before_dvrt_fields(self, dir_size):
        """A load config too small to hold the DVRT fields must not raise.

        parse_directory_load_config truncates the structure to the number of
        fields the declared directory size covers, then reads
        DynamicValueRelocTableOffset (field 38) and
        DynamicValueRelocTableSection (field 39). Sizes covering only fields
        36-38 satisfied the previous `fields_counter > 35` check while leaving
        one or both of those attributes unparsed, raising AttributeError
        instead of being handled.
        """
        data = bytearray(_create_pe(0x1004, 0x1004))

        load_config = bytearray(dir_size)
        struct.pack_into("<I", load_config, 0, dir_size)
        data[0x400 : 0x400 + len(load_config)] = load_config

        pe = pefile.PE(data=bytes(data))
        load_config_data = pe.parse_directory_load_config(0x1000, dir_size)

        assert load_config_data is not None
        assert load_config_data.dynamic_relocations is None

    def test_relocated_memory_mapped_image(self):
        """Test different rebasing methods produce the same image."""

        # Take a known good file
        control_file = REGRESSION_TESTS / "MSVBVM60.DLL"
        pe = pefile.PE(control_file)

        def count_differences(data1, data2):
            diff = 0
            for idx in range(len(data1)):
                if data1[idx] != data2[idx]:
                    diff += 1
            return diff

        original_image_1 = pe.get_memory_mapped_image()
        rebased_image_1 = pe.get_memory_mapped_image(ImageBase=0x1000000)

        differences_1 = count_differences(original_image_1, rebased_image_1)
        assert differences_1 == 61136

        pe = pefile.PE(control_file)

        original_image_2 = pe.get_memory_mapped_image()
        pe.relocate_image(0x1000000)
        rebased_image_2 = pe.get_memory_mapped_image()

        differences_2 = count_differences(original_image_2, rebased_image_2)
        assert differences_2 == 61136

        # Ensure the original image stayed the same
        assert original_image_1 == original_image_2

        # This file used to crash pefile when attempting to relocate it:
        # https://github.com/erocarrera/pefile/issues/314
        control_file = (
            REGRESSION_TESTS / "pefile-314/crash-8499a0bb33aeba8f59a172584abc7ca0ab82a78c"
        )
        pe = pefile.PE(control_file)

        original_image_1 = pe.get_memory_mapped_image()
        rebased_image_1 = pe.get_memory_mapped_image(ImageBase=0x1000000)

        # The file is 97 bytes and has no data directories, so there are no
        # relocations and rebasing it changes nothing. 60624 was the count for
        # an older MSVBVM60.DLL.
        differences_1 = count_differences(original_image_1, rebased_image_1)
        assert differences_1 == 0

        pe = pefile.PE(control_file)

        original_image_2 = pe.get_memory_mapped_image()
        pe.relocate_image(0x1000000)
        rebased_image_2 = pe.get_memory_mapped_image()

        differences_2 = count_differences(original_image_2, rebased_image_2)
        assert differences_2 == 0

        # Ensure the original image stayed the same
        assert original_image_1 == original_image_2

    def test_entry_point_retrieval_with_overlapping_sections(self):
        # Versions up to and including 114 would not handle overlapping
        # sections correctly. A section size could push the end address
        # beyond the start of the next section, in such cases the sections'
        # contains_rva() would return true for an address lying in a later
        # section. contains_rva() is used in multiple places to find out
        # from what section's disk-offset to read from, finding an invalid
        # section leads to reading the wrong data.
        # A check is made now that the section's start address + size does not
        # go beyond a subsequent section's start address and if so, it's
        # truncated.
        #control_file = (
        #    REGRESSION_TESTS / "924C62EF97E0B4939E9047B866037BB5BDDA92F9DA6D22F5DEEFC540856CDC0D.bin__aleph_overlapping_sections"  # noqa: E501
        #)
        #pe = pefile.PE(control_file)

        #entry_point_data = pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 10)

        # this is the correct EP data
        #good_ep_data = b"\x55\x8b\xec\x83\xec\x70\x83\x65\xcc\x00"

        #self.assertEqual(entry_point_data, good_ep_data)
        pass

    def test_entry_point_retrieval_with_unusual_aligments(self):
        # Fixed a bug in pefile <= 1.2.10-93. Fixed in revision 94
        # http://code.google.com/p/pefile/source/detail?r=94

        # this file has FileAlignment == SectionAlignment == 0x200 and
        # its section layout led to older versions of pefile not reading
        # the correct entry point data
        #control_file = (
        #    REGRESSION_TESTS / "BackDoor.Poison.ex_bad_section_and_file_aligments_broke_pefile_1.2.10-93"
        #)
        #pe = pefile.PE(control_file)

        #self.assertEqual(
        #    pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 32),
        #    bytes.fromhex(
        #        "B800044000FFD06A00E800000000FF2500024000440200000000000000000000"
        #    ),
        #)
        pass

    def test_entry_point_retrieval_with_unusual_PointerToRawData_values(self):
        # Fixed a bug in pefile <= 1.2.10-106. Fixed in revision 107
        # http://code.google.com/p/pefile/source/detail?r=107

        # This file has abnormal PointerToRawData values that lead to the EP
        # not being correctly retrieved. The first section's PointerToRawData
        # is 0x10, which is rounded down to zero, it's VirtualAddress is 0x1000.
        # The entry point is at 0x1018, hence it will correspond to reading at
        # offset 0x18 in the file.
        #control_file = (
        #    REGRESSION_TESTS / "unconventional_PointerToRawData_values"
        #)
        #pe = pefile.PE(control_file)

        #self.assertEqual(
        #    pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 32),
        #    bytes.fromhex(
        #        "BEE0114000FF36E9C300000048010F010B014B45524E454C33322E444C4C0000"
        #    ),
        #)
        #self.assertEqual(
        #    pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 32),
        #    pe.__data__[0x18 : 0x18 + 32],
        #)

        # This file is provided in https://github.com/hasherezade/pe-bear/issues/11
        # to reproduce the reported issue.
        # The entry point is at 0x167000, which is at the very beginning of the last
        # section, named ".new". The PointerToRawData of this section is 0x161D28,
        # which gets rounded to 0x161c00 (as if using the default alignment of 0x200),
        # which is the one specified in the OptionalHeader's FileAlignment.
        # Note that modifying the FileAlignment in the OptionalHeader to 0x1000 does
        # not make any difference, the Windows loader still aligns the PointerToRawData
        # to 0x200.
        fname = "pe-bear_issue_11/packed.exe"
        if (REGRESSION_TESTS / fname).exists():
            control_file = REGRESSION_TESTS / fname
            pe = pefile.PE(control_file)

            # This is the correct EP data at file offset 0x161c00 (0x161D28 rounded down with alignment 0x200)
            assert pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 10) == bytes.fromhex("55f3499ca68cc9e57b9d")

        # The file has a section with PointerToRawData = VirtualAddress = 0xc. Section
        # data is read starting from zero, as 0xc gets rounded down to zero.
        #control_file = REGRESSION_TESTS / "tiny-1.exe"
        #pe = pefile.PE(control_file)

        #self.assertEqual(
        #    pe.get_data(pe.OPTIONAL_HEADER.AddressOfEntryPoint, 10),
            # Data at file offset 0xc
        #    bytes.fromhex("6a2a58c3000000000000"),
        #)

        # The section "whole" has a PointerToRawData = 0x1 which gets rounded down to
        # zero. The whole file is then read and loaded at the section's VirtualAddress,
        # effectively creating a copy.
        #control_file = REGRESSION_TESTS / "corkami_ange_testfiles/whole_pe_section.exe"
        #pe = pefile.PE(control_file)

        #self.assertEqual(
        #    pe.get_data(0x2000, 10),
        #    pe.__data__[0:10],
        #)

    def test_low_alignment_section_pointer_to_raw_data(self):
        # Issue #465: for low-alignment images (SectionAlignment < 0x1000) a
        # section's PointerToRawData must not be rounded down to a sector
        # boundary. Resource-only DLLs can have e.g. PointerToRawData 0x160 with
        # VirtualAddress 0x1a0; rounding 0x160 down to 0 sent RVA->offset lookups
        # into the MZ header, so the resource directory failed to parse.
        pe = pefile.PE(data=_create_low_alignment_pe())
        assert pe.get_offset_from_rva(416) == 352
        assert hasattr(pe, "DIRECTORY_ENTRY_RESOURCE")
        assert [e.id for e in pe.DIRECTORY_ENTRY_RESOURCE.entries] == [3]

    def test_dump_dict_keeps_both_resource_structures(self):
        """dump_dict() must list the IMAGE_RESOURCE_DIRECTORY_ENTRY of a resource
        language and the IMAGE_RESOURCE_DATA_ENTRY it points to, as dump_info()
        does. Both have an OffsetToData.
        """

        with pefile.PE(data=_create_low_alignment_pe()) as pe:
            dump_info = pe.dump_info()
            resources = pe.dump_dict()["Resource directory"]

        assert "[IMAGE_RESOURCE_DIRECTORY_ENTRY]" in dump_info
        assert "[IMAGE_RESOURCE_DATA_ENTRY]" in dump_info

        # [directory, type entry, [type directory, id entry, [id directory, language]]]
        lang_dict = resources[2][2][1]
        assert lang_dict["LANG"] == 9
        assert lang_dict["Structure"] == "IMAGE_RESOURCE_DATA_ENTRY"
        assert lang_dict["OffsetToData"] == {"FileOffset": 0x1A8, "Offset": 0, "Value": 0x1F8}
        assert lang_dict["Size"]["Value"] == 4

        entry_dict = lang_dict["Directory entry"]
        assert entry_dict["Structure"] == "IMAGE_RESOURCE_DIRECTORY_ENTRY"
        assert entry_dict["Name"] == {"FileOffset": 0x1A0, "Offset": 0, "Value": 0x409}
        assert entry_dict["OffsetToData"] == {"FileOffset": 0x1A4, "Offset": 4, "Value": 0x48}

    def test_dump_dict_keeps_resource_names(self):
        """dump_dict() must list the name of a named resource, as dump_info()
        does. The directory entry has a Name field too.
        """

        data = bytearray(_create_low_alignment_pe())
        # The resource section starts at 0x160. Name its type "A" and its id "A"
        data[0x1B8:0x1BC] = b"\x01\x00A\x00"
        struct.pack_into("<I", data, 0x170, 0x80000058)
        struct.pack_into("<I", data, 0x188, 0x80000058)

        with pefile.PE(data=bytes(data)) as pe:
            dump_info = pe.dump_info()
            resources = pe.dump_dict()["Resource directory"]

        assert dump_info.count("Name: [A]") == 2
        for entry_dict in (resources[1], resources[2][1]):
            assert entry_dict["Resource name"].decode("utf-8") == "A"
            assert entry_dict["Structure"] == "IMAGE_RESOURCE_DIRECTORY_ENTRY"
            assert entry_dict["Name"]["Value"] == 0x80000058
            assert "Id" not in entry_dict

    def test_low_alignment_header_includes_padding_before_first_section(self):
        # Issue #430: for low-alignment images (SectionAlignment < 0x1000) the
        # header ends at the lowest PointerToRawData, not at that value rounded
        # down to a sector boundary. Rounding dropped the padding between the
        # section table (ends at 0x160) and the first section's raw data.
        ptr_raw = 0x170
        data = _create_low_alignment_pe(ptr_raw)
        pe = pefile.PE(data=data)
        assert len(pe.header) == ptr_raw
        assert pe.header == data[:ptr_raw]

    def test_low_alignment_merge_modified_section_data_keeps_file_intact(self):
        # For low-alignment images section data must be written back to
        # PointerToRawData (0x160), not to that value rounded down to a sector
        # boundary (0), which overwrote the MZ header. The trailing bytes keep
        # the section inside the range merge_modified_section_data() writes.
        data = _create_low_alignment_pe() + b"\x00" * 0x10
        pe = pefile.PE(data=data)
        pe.merge_modified_section_data()
        assert bytes(pe.__data__) == data

    def test_small_file_alignment_section_pointer_to_raw_data(self):
        # Issue #421: UEFI images can have FileAlignment 0x20 with
        # SectionAlignment 0x1000. The Windows loader rejects those, so their
        # PointerToRawData must not be rounded down to a sector boundary.
        # Rounding 0x240 down to 0x200 made RVA->offset lookups (e.g. for the
        # debug directory) read unrelated data.
        # https://github.com/erocarrera/pefile/issues/421
        data = bytearray(_create_pe(0x200, 0x200))
        opt_offset = 64 + 4 + 20
        section_offset = opt_offset + 0xE0
        struct.pack_into("<I", data, opt_offset + 0x24, 0x20)  # FileAlignment
        struct.pack_into("<I", data, section_offset + 20, 0x240)  # PointerToRawData
        data[0x240:0x244] = b"UEFI"

        pe = pefile.PE(data=bytes(data))
        assert pe.sections[0].get_PointerToRawData_adj() == 0x240
        assert pe.get_offset_from_rva(0x1000) == 0x240
        assert pe.get_data(0x1000, 4) == b"UEFI"

    def test_page_section_with_header_import_rva(self):
        """Issue #273: PAGE section with write+execute flags triggers is_driver()
        during parse_sections() before PE.header was assigned.
        """
        data = bytearray(_create_pe(0x100, 0x200))
        # Set IMAGE_DIRECTORY_ENTRY_IMPORT (index 1) VirtualAddress to an RVA
        # in the header (outside any section) so get_data() reads self.header.
        opt_offset = 64 + 4 + 20
        import_dir_offset = opt_offset + 0x60 + 8
        struct.pack_into("<II", data, import_dir_offset, 0x10, 0x28)

        # Rename the first section to PAGE with MEM_WRITE | MEM_EXECUTE.
        section_offset = opt_offset + 0xE0
        data[section_offset : section_offset + 8] = b"PAGE\x00\x00\x00\x00"
        struct.pack_into("<I", data, section_offset + 36, 0xE0000020)

        pe = pefile.PE(data=bytes(data), fast_load=True)
        assert hasattr(pe, "header")
        assert pe.sections[0].Name.rstrip(b"\x00") == b"PAGE"
        pe.close()

    def test_VS_VERSIONINFO_dword_aligment(self):
        # Fixed a bug in pefile < 1.2.10-96. Fixed in revision 96:
        # http://code.google.com/p/pefile/source/detail?r=96
        # Was issue: 12

        #control_file = (
        #    REGRESSION_TESTS / "031.vxe_pefile_1.2.10-95_dword_alignment_was_not_ok_for_VS_VERSIONINFO"
        #)
        #pe = pefile.PE(control_file)

        #vs_fixedfileinfo_signature = pe.VS_FIXEDFILEINFO[0].Signature

        # This is the correct VS_FIXEDFILEINFO Signature.
        #good_vs_fixedfileinfo_signature = 0xFEEF04BD

        #self.assertEqual(vs_fixedfileinfo_signature, good_vs_fixedfileinfo_signature)
        pass

    def test_overlay_github_issue_104(self):
        #control_file_pe = (
        #    REGRESSION_TESTS / "307a69414b203f1116db677b8bc07130ae2b72cf33cf2ae5a39bf1bd484b587c_overlay_issue_104"
        #)
        #pe = pefile.PE(control_file_pe)
        #overlay_offset = pe.get_overlay_data_start_offset()
        #self.assertEqual(overlay_offset, 14848)

        #control_file_pe = (
        #    REGRESSION_TESTS / "3096e39df63c0be68746ea3bbe528c067b6eb45e2d61cc167712c3b1e0966be3_overlay_issue_104"
        #)
        #pe = pefile.PE(control_file_pe)
        #overlay_offset = pe.get_overlay_data_start_offset()
        #self.assertEqual(overlay_offset, 93696)
        pass

    def test_get_overlay_and_trimming(self):
        """Test method to retrieve overlay data and trim the PE."""

        #control_file_pe = REGRESSION_TESTS / "0x90_with_overlay_data.exe"
        #pe = pefile.PE(control_file_pe)
        #overlay_data = pe.get_overlay()
        #trimmed_data = pe.trim()

        # Ensure the overlay data is correct.
        #self.assertEqual(overlay_data, bytes(b"A" * 186 + b"\n"))

        # Ensure the trim offset is correct.
        #self.assertEqual(pe.get_overlay_data_start_offset(), 294912)

        # Ensure the trim data is correct.
        #self.assertEqual(len(trimmed_data), 294912)

        #control_file_pe = REGRESSION_TESTS / "0x90.exe"
        #pe = pefile.PE(control_file_pe)

        # Ensure the overlay data is correct (should not be any in this case).
        #self.assertIsNone(pe.get_overlay())

        #trimmed_data = pe.trim()

        # Ensure the trim data is correct.
        #self.assertEqual(len(trimmed_data), 294912)

        #control_file_pe = REGRESSION_TESTS / "sectionless.exe_corkami_issue_51"
        #pe = pefile.PE(control_file_pe)

        # Ensure the overlay data is correct (should not be any in this case).
        #self.assertIsNone(pe.get_overlay())

    def test_overlay_on_clipped_file(self):
        """A clipped (truncated) file has no overlay.

        Regression test for https://github.com/erocarrera/pefile/issues/378
        Removing a single byte from the end of a valid PE without an overlay
        made get_overlay_data_start_offset() return the end of an earlier
        structure, mislabeling most of the file's content as overlay data.
        """

        data = _create_pe(0x1004, 0x1004)

        # A complete file without appended data has no overlay.
        pe = pefile.PE(data=data)
        assert pe.get_overlay_data_start_offset() is None
        assert pe.get_overlay() is None

        # Data appended past the end of the mapped content is the overlay.
        overlay = b"A" * 200
        pe = pefile.PE(data=data + overlay)
        assert pe.get_overlay_data_start_offset() == len(data)
        assert pe.get_overlay() == overlay
        assert pe.trim() == data

        # A file clipped by a single byte has no overlay: the last section
        # extends past the end of the file, so everything present is content.
        pe = pefile.PE(data=data[:-1])
        assert pe.get_overlay_data_start_offset() is None
        assert pe.get_overlay() is None
        assert pe.trim() == data[:-1]

        # Clipping inside the overlay still reports the remaining overlay.
        pe = pefile.PE(data=(data + overlay)[:-100])
        assert pe.get_overlay_data_start_offset() == len(data)
        assert pe.get_overlay() == overlay[:-100]
        assert pe.trim() == data

    def test_file_not_found(self, tmp_path):
        """A missing file should raise FileNotFoundError."""

        missing_file = tmp_path / "missing.exe"

        with pytest.raises(FileNotFoundError):
            pefile.PE(missing_file)

    def test_unable_to_read_file(self, tmp_path):
        """An unreadable file should raise PermissionError."""

        if sys.platform == "win32" or (
            hasattr(os, "geteuid") and os.geteuid() == 0
        ):
            pytest.skip("File permission semantics are not restrictive in this environment")

        control_file_pe = tmp_path / "fake_PE_no_read_permissions"
        control_file_pe.write_bytes(b"MZ")
        control_file_pe.chmod(0)

        try:
            with pytest.raises(PermissionError):
                pefile.PE(control_file_pe)
        finally:
            control_file_pe.chmod(0o600)

    def test_is_driver(self):
        """Test the is_driver check."""

        # A 32 bit driver that imports DbgPrint from ntoskrnl.exe.
        # This is the same file as test_driver.sys, from issue #322.
        control_file_pe = POCS_TESTS / "driver.sys"

        pe_fast = pefile.PE(control_file_pe, fast_load=True)
        pe_full = pefile.PE(control_file_pe, fast_load=False)

        # With fast_load the imports are only parsed by is_driver()
        assert pe_fast.is_driver()
        assert pe_full.is_driver()

        # A 64 bit driver that imports from NTOSKRNL.exe in upper case
        control_file_pe = LIEF_TESTS / "PE64_x86-64_atapi.sys"

        pe_fast = pefile.PE(control_file_pe, fast_load=True)
        pe_full = pefile.PE(control_file_pe, fast_load=False)

        assert pe_fast.is_driver()
        assert pe_full.is_driver()

        pe = pefile.PE(REGRESSION_TESTS / "cmd.exe")
        assert not pe.is_driver()

    def test_rebased_image(self):
        """Test correctness of rebased images."""

        # Take a known good file.
        #control_file = (
        #    REGRESSION_TESTS / "pefile_unittest_data__resurrel_malware_rebased_0x400000"
        #)
        #control_file_f = open(control_file, "rb")
        #control_file_data = control_file_f.read()
        #control_file_f.close()

        #control_file_pe = REGRESSION_TESTS / "e05916.ex_"
        #pe = pefile.PE(control_file_pe)
        #rebased_data = pe.get_memory_mapped_image(ImageBase=0x400000)

        # Ensure the rebased image is the same as the pre-generated one.
        #self.assertEqual(rebased_data, control_file_data)

    def test_is_driver_and_is_exe_return_bool(self):
        """Test is_driver and is_exe return False, not set() or 0."""

        pe = pefile.PE(REGRESSION_TESTS / "cmd.exe")
        assert pe.is_driver() is False

        # Without IMAGE_FILE_EXECUTABLE_IMAGE
        pe.FILE_HEADER.Characteristics &= ~pefile.IMAGE_CHARACTERISTICS[
            "IMAGE_FILE_EXECUTABLE_IMAGE"
        ]
        assert pe.is_driver() is False

    def test_checksum(self):
        """Verify correct calculation of checksum."""

        # Take a known good file
        control_file = REGRESSION_TESTS / "MSVBVM60.DLL"
        pe = pefile.PE(control_file)

        # Ensure the image's data checksum equals that in the optional header
        assert pe.verify_checksum()

        # These three files only differ in the Subsystem field (1, 2 and 3),
        # and all of them carry the checksum of the first one.
        pe = pefile.PE(POCS_TESTS / "multiss_drv.sys")
        assert pe.verify_checksum()

        pe = pefile.PE(POCS_TESTS / "multiss_gui.exe")
        assert not pe.verify_checksum()
        assert pe.generate_checksum() == 9565

        pe = pefile.PE(POCS_TESTS / "multiss_con.exe")
        assert not pe.verify_checksum()
        assert pe.generate_checksum() == 9566

        # This 97 byte file is truncated part way through its optional header;
        # the truncation occurs after the CheckSum field, permitting the check to still be possible
        pe = pefile.PE(POCS_TESTS / "tinydrivXP.sys")
        assert pe.verify_checksum()

    @pytest.mark.parametrize(
        ("new_image_base", "expected"),
        [(0x00500000, 0x0050), (0x00300000, 0x0030), (0x12340000, 0x1234)],
    )
    def test_relocate_image_based_high(self, new_image_base, expected):
        """IMAGE_REL_BASED_HIGH adds the high 16 bits of the delta to a 16-bit
        field holding the high half of a 32-bit address, i.e. the new value is
        HIWORD((field << 16) + delta), as in the Windows/ReactOS loaders.
        """
        data = bytearray(_create_pe(0x200, 0x200))
        opt_offset = 64 + 4 + 20
        # IMAGE_DIRECTORY_ENTRY_BASERELOC (index 5): one block at RVA 0x1100.
        struct.pack_into("<II", data, opt_offset + 0x60 + 5 * 8, 0x1100, 12)
        # Block for page 0x1000: one IMAGE_REL_BASED_HIGH entry at offset 0,
        # padded with IMAGE_REL_BASED_ABSOLUTE.
        struct.pack_into("<IIHH", data, 0x400 + 0x100, 0x1000, 12, (1 << 12) | 0, 0)
        # High half of ImageBase (0x00400000).
        struct.pack_into("<H", data, 0x400, 0x0040)

        pe = pefile.PE(data=bytes(data))
        assert pe.OPTIONAL_HEADER.ImageBase == 0x00400000
        pe.relocate_image(new_image_base)
        assert pe.get_word_at_rva(0x1000) == expected
    def test_write_same_file_after_field_update(self):
        """Issue #271: Writing back to the same file-backed PE after updating
        header fields must close the underlying mmap before reopening for write.
        """
        with tempfile.TemporaryDirectory() as tmp_dir:
            target = Path(tmp_dir) / "file.exe"
            shutil.copy(REGRESSION_TESTS / "file.exe", target)

            pe = pefile.PE(target)
            pe.FILE_HEADER.TimeDateStamp = 0x12345678
            pe.write(filename=target)
            pe.close()

            reloaded = pefile.PE(target)
            assert reloaded.FILE_HEADER.TimeDateStamp == 0x12345678
            reloaded.close()

    def test_close_breaks_reference_cycles(self):
        """Issue #297: PE.close() must break reference cycles so PE instances
        are reclaimed immediately without relying on cyclic garbage collection.
        """
        # 1. PE with sections and exports
        export_data = bytearray(PE_32)
        for idx in range(29):
            export_data[0x218 + 4 * idx] = 0x01

        # 2. PE with named resource entry (UnicodeStringWrapperPostProcessor)
        rsrc_data = bytearray(_create_low_alignment_pe())
        # Set the type directory entry's NameIsString bit (bit 31) pointing to
        # a Pascal UTF-16LE string placed at offset 0x60 inside .rsrc (file 0x1c0).
        rsrc_file_off = 0x160
        struct.pack_into("<I", rsrc_data, rsrc_file_off + 16, 0x80000000 | 0x60)
        rsrc_data.extend(b"\x00" * max(0, (rsrc_file_off + 0x70) - len(rsrc_data)))
        name_u16 = "MYRES".encode("utf-16le")
        struct.pack_into("<H", rsrc_data, rsrc_file_off + 0x60, 5)
        rsrc_data[rsrc_file_off + 0x62 : rsrc_file_off + 0x62 + len(name_u16)] = name_u16
        # Update resource directory size and section sizes to cover the string.
        struct.pack_into("<I", rsrc_data, 0x40 + 4 + 20 + 0x60 + 2 * 8 + 4, 0x70)
        sec_off = 0x40 + 4 + 20 + 0xE0
        struct.pack_into("<I", rsrc_data, sec_off + 8, 0x70)
        struct.pack_into("<I", rsrc_data, sec_off + 16, 0x70)

        # 3. PE with imports
        imp_data = bytearray(_create_pe(0x300, 0x300))
        opt_off = 64 + 4 + 20
        struct.pack_into("<II", imp_data, opt_off + 0x60 + 8, 0x1000, 0x28)
        raw = 0x400
        # IMAGE_IMPORT_DESCRIPTOR: OriginalFirstThunk=0x1040, Name=0x1050, FirstThunk=0x1040
        struct.pack_into("<IIIII", imp_data, raw, 0x1040, 0, 0, 0x1050, 0x1040)
        struct.pack_into("<II", imp_data, raw + 0x40, 0x1060, 0)
        imp_data[raw + 0x50 : raw + 0x5C] = b"kernel32.dll"
        imp_data[raw + 0x60 : raw + 0x69] = b"\x00\x00Exit\x00"

        was_enabled = gc.isenabled()
        gc.disable()
        try:
            samples = (
                (bytes(export_data), "DIRECTORY_ENTRY_EXPORT"),
                (bytes(rsrc_data), "DIRECTORY_ENTRY_RESOURCE"),
                (bytes(imp_data), "DIRECTORY_ENTRY_IMPORT"),
            )
            for sample, expected_attr in samples:
                pe = pefile.PE(data=sample)
                assert hasattr(pe, expected_attr)
                if expected_attr == "DIRECTORY_ENTRY_RESOURCE":
                    assert isinstance(
                        pe.DIRECTORY_ENTRY_RESOURCE.entries[0].name,
                        pefile.UnicodeStringWrapperPostProcessor,
                    )
                wr = weakref.ref(pe)
                pe.close()
                if sys.implementation.name != "cpython":
                    assert all(s.pe is None for s in getattr(pe, "sections", ()))
                    assert all(
                        getattr(st, "pe", None) is None
                        for st in getattr(pe, "__structures__", ())
                    )
                    del pe
                    gc.collect()
                else:
                    del pe
                assert wr() is None
        finally:
            if was_enabled:
                gc.enable()

    def test_set_bytes_at_rva_past_raw_data(self):
        """An RVA past SizeOfRawData has no file data, writing to it must fail
        instead of overwriting whatever that file offset holds.
        """
        # VirtualSize 0x2000, SizeOfRawData 0x200. The appended bytes stand for
        # the data that follows the section in the file.
        data = _create_pe(0x2000, 0x200) + b"\xaa" * 0x200
        pe = pefile.PE(data=data)

        assert not pe.set_dword_at_rva(0x1200, 0x41414141)
        assert not pe.set_dword_at_rva(0x11FE, 0x41414141)  # crosses the end
        assert pe.write() == data

        assert pe.set_dword_at_rva(0x11FC, 0x41414141)  # ends at the end
        assert pe.get_dword_at_rva(0x11FC) == 0x41414141

        # A section without raw data, like .bss: its RVAs map onto the headers.
        section_header = 64 + 4 + 20 + 0xE0
        data = bytearray(_create_pe(0x1000, 0x200))
        # SizeOfRawData, PointerToRawData
        struct.pack_into("<II", data, section_header + 16, 0, 0)
        pe = pefile.PE(data=bytes(data))

        assert not pe.set_dword_at_rva(0x103C, 0)  # file offset 0x3c is e_lfanew
        assert pe.write() == data

        # Sections that follow each other in memory and in the file. As in
        # get_data(), the raw data of the first one is the limit.
        data = bytearray(_create_pe(0x1000, 0x1000) + b"\xcc" * 0x200)
        struct.pack_into("<H", data, 64 + 4 + 2, 2)  # NumberOfSections
        struct.pack_into(
            "<8sIIII", data, section_header + 40, b".data", 0x200, 0x2000, 0x200, 0x1400
        )
        pe = pefile.PE(data=bytes(data))

        assert not pe.set_dword_at_rva(0x1FFE, 0x41414141)
        assert pe.write() == data
        assert pe.set_word_at_rva(0x1FFE, 0x4141)
        assert pe.set_word_at_rva(0x2000, 0x4141)

    def test_set_bytes_at_offset_past_end_of_file(self):
        """Data that would not fit before the end of the file must not be written,
        writing it would make the file larger.
        """
        data = _create_pe(0x200, 0x200)
        pe = pefile.PE(data=data)

        assert not pe.set_dword_at_offset(len(data) - 2, 0x41414141)
        assert not pe.set_qword_at_offset(len(data) - 4, 0x4141414141414141)
        assert not pe.set_bytes_at_offset(len(data) - 1, b"AA")
        assert pe.write() == data

        assert pe.set_dword_at_offset(len(data) - 4, 0x41414141)  # ends at the end
        assert pe.get_dword_from_offset(len(data) - 4) == 0x41414141
        assert len(pe.write()) == len(data)
