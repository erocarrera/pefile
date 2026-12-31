import pefile


def test_arm64_machine_types_round_trip():
    for value, name in (
        (0xAA64, "IMAGE_FILE_MACHINE_ARM64"),
        (0xA641, "IMAGE_FILE_MACHINE_ARM64EC"),
        (0xA64E, "IMAGE_FILE_MACHINE_ARM64X"),
    ):
        assert pefile.MACHINE_TYPE[value] == name
        assert pefile.MACHINE_TYPE[name] == value
