import unittest
from decimal import Decimal

from lambda_functions.data_lookup import handler


class ConvertDecimalsTests(unittest.TestCase):
    def test_converts_nested_dynamodb_numbers_to_json_numbers(self):
        payload = {
            "whole": Decimal("2"),
            "fractional": Decimal("19.95"),
            "nested": [Decimal("3"), {"value": Decimal("0.5")}],
        }

        self.assertEqual(
            handler._convert_decimals(payload),
            {
                "whole": 2,
                "fractional": 19.95,
                "nested": [3, {"value": 0.5}],
            },
        )


if __name__ == "__main__":
    unittest.main()
