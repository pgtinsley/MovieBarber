import unittest

from quote_match import TimedWord, find_quote_matches, normalize_tokens


class QuoteMatchTests(unittest.TestCase):
    def test_normalization(self):
        self.assertEqual(normalize_tokens("Why—so serious?!"), ["why", "so", "serious"])

    def test_finds_exact_quote_with_timestamps(self):
        words = [
            TimedWord("Some", 0.0, 0.3),
            TimedWord("men", 0.3, 0.6),
            TimedWord("just", 0.6, 0.9),
            TimedWord("want", 0.9, 1.1),
            TimedWord("to", 1.1, 1.2),
            TimedWord("watch", 1.2, 1.5),
            TimedWord("the", 1.5, 1.6),
            TimedWord("world", 1.6, 1.9),
            TimedWord("burn", 1.9, 2.2),
        ]
        match = find_quote_matches(words, "want to watch the world burn", limit=1)[0]
        self.assertGreater(match["score"], 0.95)
        self.assertEqual(match["start"], 0.9)
        self.assertEqual(match["end"], 2.2)

    def test_tolerates_transcription_difference(self):
        words = [
            TimedWord("I'll", 3.0, 3.2),
            TimedWord("make", 3.2, 3.5),
            TimedWord("him", 3.5, 3.7),
            TimedWord("an", 3.7, 3.8),
            TimedWord("offer", 3.8, 4.1),
            TimedWord("he", 4.1, 4.2),
            TimedWord("can't", 4.2, 4.5),
            TimedWord("refuse", 4.5, 4.8),
        ]
        match = find_quote_matches(words, "I will make him an offer he cannot refuse", limit=1)[0]
        self.assertGreater(match["score"], 0.7)


if __name__ == "__main__":
    unittest.main()
