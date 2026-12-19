from __future__ import annotations

import difflib
import os
import sys
from hashlib import sha256
from pathlib import Path, PurePath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


import pytest

import pefile
from tests import LIEF_TESTS, POCS_TESTS, REGRESSION_TESTS

if sys.version_info >= (3, 12):
    def unified_walk(top: str | Path, **kwargs) -> Iterable[tuple[Path, list[str], list[str]]]:
        """Uses the native Path.walk available in Python 3.12+."""
        # Path.walk yields (root_path_object, dirnames, filenames)
        return Path(top).walk(**kwargs)
else:
    def unified_walk(top: str | Path, **kwargs) -> Iterable[tuple[Path, list[str], list[str]]]:
        """Fallback for Python < 3.12 using os.walk."""
        # os.walk yields (root_string, dirnames, filenames)
        for root, dirs, files in os.walk(top, **kwargs):
            yield Path(root), dirs, files

def _load_test_files():
    return tuple(
        dirpath / filename
        for test_dir in (REGRESSION_TESTS, POCS_TESTS, LIEF_TESTS)
        for dirpath, _, filenames in unified_walk(test_dir)
        for filename in filenames
        if not filename.endswith((".dmp", ".ABOUT", "empty_file"))
    )
@pytest.mark.parametrize(
    ("pe_filename", "regenerate"),
    [(pe_filename, False) for pe_filename in _load_test_files()],
)
def test_pe_image_regression_test(pe_filename, regenerate):
    pe = pefile.PE(pe_filename)
    pe_file_data = pe.dump_info()
    pe.dump_dict()  # Make sure that it does not fail
    pe_file_data = pe_file_data.replace("\n\r", "\n")

    control_data_filename = f"{pe_filename}.dmp"

    if regenerate:
        with open(control_data_filename, "wb") as f:
            f.write(pe_file_data.encode("utf-8", "backslashreplace"))
        return

    with open(control_data_filename, "rb") as f:
        control_data = f.read()

    pe_file_data_hash = sha256(
        pe_file_data.encode("utf-8", "backslashreplace")
    ).hexdigest()
    control_data_hash = sha256(control_data).hexdigest()

    diff_lines_added_count = 0
    diff_lines_removed_count = 0
    lines_to_ignore = 0

    if control_data_hash != pe_file_data_hash:
        print(f"\nHash differs for [{PurePath(pe_filename).name}]")

        control_file_lines = list(control_data.decode("utf-8").splitlines())
        pefile_lines = pe_file_data.splitlines()

        diff = difflib.ndiff(control_file_lines, pefile_lines)

        # Check the diff
        for line in diff:
            # Count all changed lines
            if line.startswith("+ "):
                diff_lines_added_count += 1
                # Windows returns slightly different date strings,
                # ignore those.
                if "TimeDateStamp" in line:
                    lines_to_ignore += 1
            if line.startswith("- "):
                diff_lines_removed_count += 1
                # Same as before, the condition is here, in both
                # places because we want to count only the lines in
                # which TimeDateStamp appears that are different, the
                # identical ones are good.
                if "TimeDateStamp" in line:
                    lines_to_ignore += 1

        if (
            diff_lines_removed_count == diff_lines_added_count
            and lines_to_ignore
            == diff_lines_removed_count + diff_lines_added_count
        ):
            print("Differences are in TimeDateStamp formatting, ignoring...")

        else:
            assert pe_file_data == control_data.decode("utf-8")
