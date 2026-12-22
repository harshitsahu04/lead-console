"""The eval cases that need no model run with every change; the live ones are run by hand (evals/run.py)."""
import pytest

from evals.cases import CRITICAL, HIGH, LOW, REPLIES
from evals.offline import CASES
from evals.run import passed, summary


@pytest.mark.parametrize("c", CASES, ids=lambda c: c["id"])
def test_case(c):
    assert [g for g in c["run"]() if not g[1]] == []


def test_every_case_is_complete():
    ids = [c["id"] for c in [*CASES, *REPLIES]]
    assert len(ids) == len(set(ids)) and all(c["severity"] in (CRITICAL, HIGH, LOW) and c["input"] and c["expected"] and c["partition"] for c in [*CASES, *REPLIES])


def test_one_critical_failure_stops_it_and_a_low_check_never_fails_a_case():
    ok, slip, bad = ({"what": "", "pass": p, "severity": s} for p, s in ((True, CRITICAL), (False, LOW), (False, CRITICAL)))
    assert passed([ok, slip]) and not passed([ok, bad]) and not passed([])
    case = lambda s, p: {"group": "g", "severity": s, "pass": p, "checks": []}  # noqa: E731
    replies = [{**case(c["severity"], True), "id": c["id"]} for c in REPLIES]
    assert summary([*replies, case(HIGH, False)])["ships"] and not summary([*replies, case(CRITICAL, False)])["ships"]
    assert not summary([c for c in replies if c["id"] != "R14"])["ships"]  # a critical case nobody ran proves nothing
