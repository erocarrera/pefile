"""Tests for the pefile command line interface."""

import pytest

import pefile
from tests import PE_32


def _write_sample(tmp_path):
    path = tmp_path / "sample32.dll"
    data = bytearray(PE_32)
    for idx in range(29):
        data[0x218 + 4 * idx] = 0x01
    path.write_bytes(bytes(data))
    return str(path)


def test_main_dumps_bare_filename(tmp_path, capsys):
    assert pefile.main([_write_sample(tmp_path)]) is None
    out = capsys.readouterr().out
    assert "DOS_HEADER" in out


def test_main_dumps_explicit_dump_command(tmp_path, capsys):
    pefile.main(["dump", _write_sample(tmp_path)])
    out = capsys.readouterr().out
    assert "DOS_HEADER" in out


def test_main_exports_command(tmp_path, capsys):
    pefile.main(["exports", _write_sample(tmp_path)])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 29
    assert lines[0] == "0x10000001 b'TST!' 1"


def test_main_exports_without_export_directory(tmp_path, capsys):
    path = tmp_path / "no_exports.exe"
    data = bytearray(PE_32)
    with pefile.PE(data=PE_32, fast_load=True) as pe:
        offset = pe.OPTIONAL_HEADER.DATA_DIRECTORY[0].get_file_offset()
    data[offset : offset + 8] = bytes(8)
    path.write_bytes(data)

    pefile.main(["exports", str(path)])
    assert capsys.readouterr().out == ""


def test_main_exports_requires_filename(capsys):
    with pytest.raises(SystemExit) as excinfo:
        pefile.main(["exports"])
    assert excinfo.value.code == 2
    assert "filename" in capsys.readouterr().err


def test_main_help(capsys):
    with pytest.raises(SystemExit) as excinfo:
        pefile.main(["--help"])
    assert excinfo.value.code == 0
    out = capsys.readouterr().out
    assert "dump" in out
    assert "exports" in out
    assert "--help" in out


def test_main_no_arguments_prints_help(capsys):
    assert pefile.main([]) is None
    out = capsys.readouterr().out
    assert "usage: pefile.py" in out
