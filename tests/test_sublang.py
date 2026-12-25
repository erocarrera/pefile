import pytest

import pefile


@pytest.mark.parametrize(
    ("lang", "sublang", "expected"),
    [
        ("LANG_ENGLISH", 0x01, "SUBLANG_ENGLISH_US"),
        ("LANG_ENGLISH", 0x10, "SUBLANG_ENGLISH_INDIA"),
        ("LANG_ARABIC", 0x10, "SUBLANG_ARABIC_QATAR"),
        ("LANG_SERBIAN", 0x09, "SUBLANG_SERBIAN_SERBIA_LATIN"),
        # No name of their own, but these values mean the same for every language
        ("LANG_POLISH", 0x00, "SUBLANG_NEUTRAL"),
        ("LANG_POLISH", 0x01, "SUBLANG_DEFAULT"),
        ("LANG_TAMIL", 0x02, "SUBLANG_SYS_DEFAULT"),
        # Only other languages have a name for these values
        ("LANG_SAAMI", 0x03, "*unknown*"),
        ("LANG_POLISH", 0x10, "*unknown*"),
        ("LANG_ENGLISH", 0x3F, "*unknown*"),
    ],
)
def test_sublang_name_belongs_to_lang(lang, sublang, expected):
    assert pefile.get_sublang_name_for_lang(pefile.LANG[lang], sublang) == expected
