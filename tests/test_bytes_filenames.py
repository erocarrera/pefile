import os

import pytest

import pefile
import peutils
from tests import _create_pe


def test_pe_bytes_filename(tmp_path):
    path = tmp_path / "input.exe"
    path.write_bytes(_create_pe(0x200, 0x200))
    with pefile.PE(name=os.fsencode(path)) as pe:
        assert pe.FILE_HEADER.NumberOfSections == 1


def test_write_bytes_filename(tmp_path):
    path = tmp_path / "output.exe"
    with pefile.PE(data=_create_pe(0x200, 0x200)) as pe:
        pe.write(filename=os.fsencode(path))
        assert path.read_bytes() == pe.write()


@pytest.mark.parametrize("method", ["constructor", "load"])
def test_signature_database_bytes_filename(tmp_path, method):
    path = tmp_path / "userdb.txt"
    path.write_text("[sample]\nsignature = 4D 5A\nep_only = true\n", encoding="ascii")
    filename = os.fsencode(path)
    if method == "constructor":
        database = peutils.SignatureDatabase(filename=filename)
    else:
        database = peutils.SignatureDatabase()
        database.load(filename=filename)
    assert database.match_data(b"MZ") == (0, [["sample"]])
