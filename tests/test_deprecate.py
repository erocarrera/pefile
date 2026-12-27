
import pytest

import pefile
from tests import PE_32


class TestDeprecatedPEArguments:
    @pytest.mark.parametrize(
        ("positional", "expected_symbol_limit", "expected_repeated_limit"),
        [
            ((None, bytes(PE_32), None, 100), 100, 120),
            ((None, bytes(PE_32), None, 100, 7), 100, 7),
        ],
    )
    def test_deprecated_positional_export_limits(
        self,
        positional,
        expected_symbol_limit,
        expected_repeated_limit,
    ):
        with pytest.warns(
            DeprecationWarning,
            match="Passing max_symbol_exports and max_repeated_symbol positionally",
        ):
            pe = pefile.PE(*positional)

        assert pe.max_symbol_exports == expected_symbol_limit
        assert pe.max_repeated_symbol == expected_repeated_limit
        pe.close()

    def test_too_many_positional_arguments(self):
        with pytest.raises(
            TypeError,
            match=r"PE\.__init__.*takes from 1 to 6 positional arguments",
        ):
            pefile.PE(None, bytes(PE_32), None, 100, 7, 3)

    @pytest.mark.parametrize(
        ("positional", "keyword", "argument"),
        [
            ((None, bytes(PE_32), None, 100), {"max_symbol_exports": 200}, "max_symbol_exports"),
            (
                (None, bytes(PE_32), None, 100, 7),
                {"max_repeated_symbol": 8},
                "max_repeated_symbol",
            ),
        ],
    )
    def test_duplicate_deprecated_positional_arguments(self, positional, keyword, argument):
        with pytest.raises(
            TypeError,
            match=r"got multiple values for argument '" + argument + r"'",
        ):
            pefile.PE(*positional, **keyword)
