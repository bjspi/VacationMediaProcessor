"""The acceptance check itself: it must notice whatever is no longer as approved."""

from __future__ import annotations

import unittest

from tests.acceptance.results import Results, Selection, differences

_EVERYTHING = Selection()


def _results(**workflows: dict[str, object]) -> Results:
    """Return the results of some workflows for one sample."""
    return Results(before={"a.jpg": {"sha256": "1"}}, after={"a.jpg": workflows})


class AcceptanceResultsTests(unittest.TestCase):
    def test_same_results_are_no_difference(self) -> None:
        approved = _results(standard={"name": "b.jpg", "percent_of_size": 50})
        latest = _results(standard={"name": "b.jpg", "percent_of_size": 52})
        self.assertEqual(differences(approved, latest, _EVERYTHING), [])

    def test_every_kind_of_difference_is_reported(self) -> None:
        approved = _results(standard={"name": "b.jpg", "percent_of_size": 50})
        failed = _results(standard={"name": "b.jpg", "percent_of_size": 50})
        failed.errors["standard"] = ["locked"]
        other_sample = _results(standard={"name": "b.jpg", "percent_of_size": 50})
        other_sample.before["a.jpg"] = {"sha256": "2"}
        for what, latest in (
            ("another name", _results(standard={"name": "c.jpg", "percent_of_size": 50})),
            ("a new fact", _results(standard={"name": "b.jpg", "percent_of_size": 50, "camera": "x"})),
            ("much larger", _results(standard={"name": "b.jpg", "percent_of_size": 90})),
            ("an error", failed),
            ("another sample", other_sample),
            ("no such workflow any more", _results()),
            ("no result at all", Results()),
        ):
            with self.subTest(what):
                self.assertTrue(differences(approved, latest, _EVERYTHING))

    def test_what_was_not_selected_is_not_missing(self) -> None:
        approved = _results(standard={"name": "b.jpg"}, rename={"name": "c.jpg"})
        latest = _results(standard={"name": "b.jpg"})
        self.assertEqual(differences(approved, latest, Selection(workflow="standard")), [])
        self.assertTrue(differences(approved, latest, Selection(workflow="*")))
