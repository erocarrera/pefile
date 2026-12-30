from __future__ import annotations

import pytest

import pefile
from tests import PE_32, PE_64, _create_low_alignment_pe, _create_pe, dump_differences

SAMPLES = {
    "PE32": bytes(PE_32),
    "PE32+": bytes(PE_64),
    "one section": _create_pe(0x1000, 0x200),
    "resources": _create_low_alignment_pe(),
}


def _dumps(data):
    with pefile.PE(data=data) as pe:
        return pe.dump_info(), pe.dump_dict()


@pytest.mark.parametrize("data", SAMPLES.values(), ids=SAMPLES.keys())
def test_dump_dict_matches_dump_info(data):
    assert dump_differences(*_dumps(data)) == []


def test_dump_differences_finds_a_renamed_structure():
    dump_info, dump_dict = _dumps(SAMPLES["resources"])

    assert "Resource directory" in dump_dict
    for name in (
        "IMAGE_DOS_HEADER",
        "IMAGE_NT_HEADERS",
        "IMAGE_FILE_HEADER",
        "IMAGE_OPTIONAL_HEADER",
        "IMAGE_SECTION_HEADER",
        "IMAGE_DIRECTORY_ENTRY_RESOURCE",
        "IMAGE_RESOURCE_DIRECTORY",
        "IMAGE_RESOURCE_DIRECTORY_ENTRY",
        "IMAGE_RESOURCE_DATA_ENTRY",
    ):
        assert f"[{name}]" in dump_info
        without = dump_info.replace(f"[{name}]", "[OTHER]")
        assert any(f"only in dump_dict(): structure ('{name}'," in line for line in dump_differences(without, dump_dict))


def test_dump_differences_finds_a_missing_header():
    dump_info, dump_dict = _dumps(SAMPLES["PE32"])
    del dump_dict["Exported symbols"]

    assert "only in dump_info(): header Exported symbols" in dump_differences(dump_info, dump_dict)


def test_dump_differences_finds_a_missing_structure():
    dump_info, dump_dict = _dumps(SAMPLES["PE32"])
    del dump_dict["PE Sections"][0]

    (difference,) = dump_differences(dump_info, dump_dict)
    assert difference.startswith("only in dump_info(): structure ('IMAGE_SECTION_HEADER', ('Name', 424, 0, '.rdata')")


def test_dump_differences_finds_a_missing_field():
    dump_info, dump_dict = _dumps(SAMPLES["PE32"])
    del dump_dict["DOS_HEADER"]["e_lfanew"]

    only_info, only_dict = dump_differences(dump_info, dump_dict)
    assert only_info.startswith("only in dump_info(): structure ('IMAGE_DOS_HEADER', ")
    assert "e_lfanew" in only_info
    assert only_dict.startswith("only in dump_dict(): structure ('IMAGE_DOS_HEADER', ")
    assert "e_lfanew" not in only_dict


@pytest.mark.parametrize(
    ("change", "changed"),
    [
        ({"Value": 0}, "('e_lfanew', 60, 60, '0x0')"),
        ({"FileOffset": 0}, "('e_lfanew', 0, 60, '0xB0')"),
        ({"Offset": 0}, "('e_lfanew', 60, 0, '0xB0')"),
    ],
    ids=["value", "file offset", "offset"],
)
def test_dump_differences_finds_a_changed_field(change, changed):
    dump_info, dump_dict = _dumps(SAMPLES["PE32"])
    dump_dict["DOS_HEADER"]["e_lfanew"].update(change)

    only_info, only_dict = dump_differences(dump_info, dump_dict)
    assert only_info.startswith("only in dump_info(): structure ('IMAGE_DOS_HEADER', ")
    assert "('e_lfanew', 60, 60, '0xB0')" in only_info
    assert only_dict.startswith("only in dump_dict(): structure ('IMAGE_DOS_HEADER', ")
    assert changed in only_dict
