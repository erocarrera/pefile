import struct

import pytest

import pefile
from tests import _create_pe


def test_is_pe_accepts_valid_data():
    assert pefile.is_pe(data=_create_pe(0x1000, 0x200)) is True


def test_is_pe_accepts_valid_path(tmp_path):
    path = tmp_path / "sample.exe"
    path.write_bytes(_create_pe(0x1000, 0x200))
    assert pefile.is_pe(str(path)) is True
    assert pefile.is_pe(name=path) is True


@pytest.mark.parametrize(
    "data",
    [
        b"",
        b"MZ",
        b"not a PE file at all" * 10,
        b"MZ" + b"\0" * 62 + struct.pack("<I", 0x40) + b"XX\0\0" + b"\0" * 64,
    ],
)
def test_is_pe_rejects_invalid_data(data):
    assert pefile.is_pe(data=data) is False


def test_is_pe_rejects_missing_file(tmp_path):
    assert pefile.is_pe(str(tmp_path / "does-not-exist.exe")) is False
