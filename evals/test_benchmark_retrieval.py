import math
import random
import unittest

from evals.benchmark_retrieval import DIMENSIONS, synthetic_vector


class RetrievalBenchmarkTests(unittest.TestCase):
    def test_synthetic_vectors_are_seeded_normalized_and_have_expected_dimensions(self):
        # The seed is deliberately predictable to verify reproducible test data.
        vector = synthetic_vector(random.Random(495))  # nosec B311

        self.assertEqual(vector, synthetic_vector(random.Random(495)))  # nosec B311
        self.assertEqual(len(vector), DIMENSIONS)
        self.assertEqual(sum(value != 0 for value in vector), 32)
        self.assertAlmostEqual(math.sqrt(sum(value * value for value in vector)), 1.0)


if __name__ == "__main__":
    unittest.main()
