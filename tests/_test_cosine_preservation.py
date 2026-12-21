"""Numerical and failure-contract tests for the shared cosine function."""
from __future__ import annotations

from decimal import Decimal, localcontext
from fractions import Fraction
import math
from pathlib import Path
import random
from statistics import median
import sys
import unittest
from unittest.mock import patch

ROOT = next(parent for parent in Path(__file__).resolve().parents
            if (parent / "tests" / "_env_guard.py").is_file())
sys.path[:0] = [str(ROOT / "tests"), str(ROOT)]
import _env_guard  # noqa: F401,E402 - isolate before importing the engine
from nevertwice import memory_hook as m  # noqa: E402


ABS_TOL = 2e-12
FLOOR = 0.40
MARGIN = 0.15
GUARD = 1e-9

# Fixed float inputs where native extended-precision products change a decision.
# These witnesses pin the legacy recall policy separately from the numeric oracle.
FLOOR_QUERY = [-0.4452952838368369, -0.9987557271149481, 0.10249145626056877, 0.6611950951379642]
FLOOR_DOCUMENT = [-0.5151978590200389, 0.09559478966693086, 0.7154837537993645, 0.46207769941739646]
MARGIN_QUERY = [-0.15489815555202857, -0.3252786400964127, -0.19527455853297804, 0.6435117564602046]
MARGIN_TOP = [0.23653804410779306, 0.20376412542467964, -0.5754099236828323, 0.7559321097869122]
MARGIN_CENTER = [-0.4026268652627374, -0.4829104749666251, -0.7774562145638091, 0.01584029584074398]
MARGIN_BACKGROUND = [0.7357185516706293, 0.21395785766959743, 0.24130460930286668, 0.5955773110170487]
MARGIN_DOCUMENTS = [MARGIN_TOP, MARGIN_CENTER, MARGIN_CENTER, MARGIN_BACKGROUND]
TIE_QUERY = [-0.9352617302429875, -0.9179609423066339, 0.07960013679942857, -0.2528762174772077]
TIE_DOCUMENTS = [
    [-0.7758726706726897, -0.2624952367299621, 0.30940983601194433, 0.4830977157639754],
    [-0.7882310390195273, -0.03285088203535308, -0.34267481529006366, -0.5100849141482393],
]


def decimal_ratio(value: Fraction) -> Decimal:
    return Decimal(value.numerator) / Decimal(value.denominator)


def exact_input_reference(a: list, b: list) -> float:
    """Exact binary-input products and sums, then high-precision normalization."""
    a_exact = [Fraction(x) for x in a]
    b_exact = [Fraction(y) for y in b]
    numerator = sum((x * y for x, y in zip(a_exact, b_exact)), start=Fraction())
    denominator_squared = sum((x * x for x in a_exact), start=Fraction()) * \
        sum((y * y for y in b_exact), start=Fraction())
    if not denominator_squared:
        return 0.0
    with localcontext() as ctx:
        ctx.prec = 90
        return float(decimal_ratio(numerator) / decimal_ratio(denominator_squared).sqrt())


def caller_norm(query: list) -> float:
    """The norm supplied by existing same-project and cross-project recall."""
    return math.sqrt(sum(value * value for value in query))


def frozen_legacy_score(a: list[float], b: list[float], norm: float | None) -> float:
    """Policy oracle for fixed witnesses, using this interpreter's original sum semantics."""
    products = [x * y for x, y in zip(a, b)]
    left = caller_norm(a) if norm is None else norm
    return sum(products) / (left * caller_norm(b))


def vector_at(score: float) -> list[float]:
    return [score, math.sqrt(1.0 - score * score)]


class CosinePreservation(unittest.TestCase):
    def assert_matches_reference(self, a, b):
        expected = exact_input_reference(a, b)
        plain = m.cosine(a, b)
        cached = m.cosine(a, b, na=caller_norm(a))
        swapped = m.cosine(b, a)
        for name, score in (("computed", plain), ("query norm supplied", cached), ("swapped", swapped)):
            with self.subTest(path=name):
                self.assertTrue(math.isfinite(score))
                self.assertLessEqual(abs(score - expected), ABS_TOL,
                                     f"{name}, got {score:.17g}, expected {expected:.17g}")
                self.assertLessEqual(abs(score), 1.0 + ABS_TOL)
        self.assertLessEqual(abs(cached - plain), ABS_TOL)

    def test_axes_and_near_parallel_opposite_orthogonal(self):
        anchor = [1.0, 1.0, 1.0, 1.0]
        cases = {
            "axis": ([1.0], [7.0]),
            "opposite axis": ([1.0], [-7.0]),
            "parallel": (anchor, [3.0, 3.0, 3.0, 3.0]),
            "near parallel": (anchor, [1.0001, 0.9999, 1.0, 1.0]),
            "near opposite": (anchor, [-1.0001, -0.9999, -1.0, -1.0]),
            "orthogonal": ([1.0, 1.0], [1.0, -1.0]),
            "near orthogonal": ([1.0, 1.0], [1.0, -1.0 + 2**-24]),
            "mixed finite JSON numbers": ([True, 4, -5.0, 7], [4, -2.0, 13, 9]),
        }
        for label, (a, b) in cases.items():
            with self.subTest(case=label):
                self.assert_matches_reference(a, b)
        self.assertEqual(m.cosine([1.0, 1.0], [1.0, -1.0]), 0.0)

    def test_cancellation_and_bge_sized_finite_vector(self):
        rng = random.Random(181)
        pairs = (
            ([1.0, 2**-22, -1.0, -2**-30] * 256, [1.0] * 1024),
            ([rng.uniform(-1.0, 1.0) for _ in range(1024)],
             [rng.uniform(-1.0, 1.0) for _ in range(1024)]),
        )
        for i, (a, b) in enumerate(pairs):
            with self.subTest(case=i):
                self.assert_matches_reference(a, b)

    def test_finite_scales_with_representable_norms(self):
        a, b = [3.0, -1.0, 2.0], [2.0, 1.0, -1.0]
        expected = exact_input_reference(a, b)
        for factor_a, factor_b in ((1e140, 1e140), (1e-140, 1e-140),
                                   (1e140, 1e-140), (1e-140, 1e140)):
            with self.subTest(scale=(factor_a, factor_b)):
                scaled_a = [x * factor_a for x in a]
                scaled_b = [y * factor_b for y in b]
                self.assert_matches_reference(scaled_a, scaled_b)
                self.assertLessEqual(abs(m.cosine(scaled_a, scaled_b) - expected), ABS_TOL)

    def test_empty_mismatched_and_zero_vectors_return_no_signal(self):
        cases = (([], []), ([1.0], []), ([1.0], [1.0, 2.0]),
                 ([0.0, -0.0], [3.0, 4.0]), ([3.0, 4.0], [0.0, -0.0]))
        for a, b in cases:
            with self.subTest(a=a, b=b):
                self.assertEqual(m.cosine(a, b), 0.0)
                self.assertEqual(m.cosine(a, b, na=caller_norm(a)), 0.0)

    def test_non_lists_and_nonnumeric_list_members_return_no_signal(self):
        valid = [3.0, 4.0]
        class ListOfNumbers(list):
            pass
        self.assert_matches_reference(ListOfNumbers(valid), valid)
        non_lists = (None, (3.0, 4.0), "34", {0: 3.0, 1: 4.0})
        bad_members = (None, "3", {"x": 3}, [3.0])
        for bad in (*non_lists, *([item, 4.0] for item in bad_members)):
            with self.subTest(bad=bad):
                self.assertEqual(m.cosine(valid, bad), 0.0)
                self.assertEqual(m.cosine(bad, valid), 0.0)
                self.assertEqual(m.cosine(valid, bad, na=5.0), 0.0)

    def test_nan_and_infinity_on_either_side_return_no_signal(self):
        valid = [3.0, 4.0]
        for value in (math.nan, math.inf, -math.inf):
            for other in (valid, [0.0, 4.0]):
                damaged = [value, 4.0]
                with self.subTest(value=value, other=other):
                    self.assertEqual(m.cosine(damaged, other), 0.0)
                    self.assertEqual(m.cosine(other, damaged), 0.0)
                    self.assertEqual(m.cosine(other, damaged, na=caller_norm(other)), 0.0)

    def test_recall_floor_margin_and_order_away_from_rounding_boundary(self):
        query = [1.0, 0.0]
        with patch.multiple(m, RETRIEVAL_SIM_FLOOR=FLOOR, RETRIEVAL_CONFIDENT_MARGIN=MARGIN):
            for side in (-1, 1):
                with self.subTest(side=side):
                    crossing = m.cosine(query, vector_at(FLOOR + side * GUARD), na=1.0)
                    self.assertEqual(crossing > FLOOR, side > 0)
                    self.assertEqual(m._low_confidence([crossing]), side < 0)
                    scores = [m.cosine(query, vector_at(value), na=1.0) for value in
                              (0.65 + side * GUARD, 0.5, 0.5, 0.2)]
                    self.assertEqual(m._low_confidence(sorted(scores, reverse=True)), side < 0)
            by_index = [vector_at(t) for t in (0.72, 0.51, 0.72 + GUARD, -0.3)]
            rank = sorted(range(len(by_index)), key=lambda i: -m.cosine(query, by_index[i]))
            self.assertEqual(rank, [2, 0, 1, 3])

    def test_legacy_recall_decisions_at_rounding_witnesses(self):
        with patch.multiple(m, RETRIEVAL_SIM_FLOOR=FLOOR, RETRIEVAL_CONFIDENT_MARGIN=MARGIN):
            for cached_norm in (False, True):
                with self.subTest(cached_norm=cached_norm):
                    floor_norm = caller_norm(FLOOR_QUERY) if cached_norm else None
                    expected_floor = frozen_legacy_score(FLOOR_QUERY, FLOOR_DOCUMENT, floor_norm)
                    actual_floor = m.cosine(FLOOR_QUERY, FLOOR_DOCUMENT, na=floor_norm)
                    self.assertEqual(actual_floor > FLOOR, expected_floor > FLOOR)
                    self.assertEqual(m._low_confidence([actual_floor]), expected_floor < FLOOR)

                    margin_norm = caller_norm(MARGIN_QUERY) if cached_norm else None
                    expected_margin = [frozen_legacy_score(MARGIN_QUERY, b, margin_norm)
                                       for b in MARGIN_DOCUMENTS]
                    actual_margin = sorted([m.cosine(MARGIN_QUERY, b, na=margin_norm)
                                            for b in MARGIN_DOCUMENTS], reverse=True)
                    expected_abstention = max(expected_margin) - median(expected_margin) < MARGIN
                    self.assertEqual(m._low_confidence(actual_margin), expected_abstention)

                    tie_norm = caller_norm(TIE_QUERY) if cached_norm else None
                    a, b = [frozen_legacy_score(TIE_QUERY, doc, tie_norm) for doc in TIE_DOCUMENTS]
                    c, d = [m.cosine(TIE_QUERY, doc, na=tie_norm) for doc in TIE_DOCUMENTS]
                    self.assertEqual((c < d, c > d), (a < b, a > b), "legacy score order changed")


if __name__ == "__main__":
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(CosinePreservation)
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(0 if result.wasSuccessful() and result.testsRun == 8 and not result.skipped else 1)
