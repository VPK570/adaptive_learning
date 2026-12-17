import unittest

from app.routers.flashcards import _card_outcomes


class TestFlashcardMasteryMapping(unittest.TestCase):
    def test_maps_results_to_card_bloom_levels(self):
        cards = [{"bloom_level": 2}, {"bloom_level": 5}]
        self.assertEqual(_card_outcomes(cards, [True, False]), [(2, True), (5, False)])

    def test_clamps_and_defaults_bloom(self):
        cards = [{"bloom_level": 0}, {"bloom_level": 9}, {}]
        self.assertEqual(
            _card_outcomes(cards, [True, False, True]),
            [(1, True), (6, False), (1, True)],
        )

    def test_rejects_result_count_mismatch(self):
        with self.assertRaisesRegex(ValueError, "saved card count"):
            _card_outcomes([{"bloom_level": 1}], [True, False])


if __name__ == "__main__":
    unittest.main()
