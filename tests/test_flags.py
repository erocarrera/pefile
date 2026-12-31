import pefile
from tests import _create_pe


def test_section_flag_set_to_false_stays_clear():
    pe = pefile.PE(data=_create_pe(0x200, 0x200))
    section = pe.sections[0]
    # _create_pe: CNT_CODE | MEM_EXECUTE | MEM_READ
    assert section.Characteristics == 0x60000020

    section.IMAGE_SCN_MEM_WRITE = False
    assert section.Characteristics == 0x60000020
    assert not pefile.PE(data=pe.write()).sections[0].IMAGE_SCN_MEM_WRITE

    section.IMAGE_SCN_MEM_EXECUTE = False
    section.IMAGE_SCN_MEM_EXECUTE = False
    assert section.Characteristics == 0x40000020


def test_unwind_flag_set_to_false_stays_clear():
    unwind_info = pefile.UnwindInfo()
    # Version 1, no flags, no unwind codes
    unwind_info.unpack_in_stages(b"\x01\x00\x00\x00")

    unwind_info.UNW_FLAG_EHANDLER = False
    assert unwind_info.Flags == 0

    unwind_info.UNW_FLAG_UHANDLER = True
    unwind_info.UNW_FLAG_UHANDLER = False
    unwind_info.UNW_FLAG_UHANDLER = False
    assert unwind_info.Flags == 0
