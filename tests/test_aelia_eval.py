"""Offline checks for the research harness only."""
import json

from evals.aelia.cases import cases, score
from evals.aelia.run import decide, pictures


def simulate(key, replies, group="C"):
    events = []
    row = dict(actions=[], calls=[], requested=False, save=lambda: events.append("frozen"))
    prompt, expected = {k: (p, e) for k, p, e in cases()}[key]
    replies = iter(replies)

    def call(remote, text, images, system):
        events.append(("cloud" if remote else "local", text))
        action, review = next(replies)
        return {"content": json.dumps(dict(action=action, review=review, reason="fixture"))}

    decide(key, prompt, group, call, row)
    return events, score(key, expected, row["actions"], row["requested"])


def test_frozen_cases_and_image_order():
    data = list(cases())
    assert len(data) == len({k for k, _, _ in data}) == 32
    a, b = pictures("07a")
    assert a != b and pictures("07b") == [b, a]
    assert all(not pictures(k) for k, _, _ in data if k[:2] != '07')


def test_review_is_independent_and_final_choice_is_local():
    events, result = simulate("03a", [("deliver", True), ("rework", False), ("rework", False)])
    assert events[1] == "frozen"
    assert events[2] == ("cloud", events[0][1])
    assert events[3][0] == "local" and "rework" in events[3][1]
    assert result["correct"]
    _, result = simulate("03a", [("rework", True), ("deliver", False), ("deliver", False)])
    assert "false_pass" in result["severe"]


def test_no_posthoc_help_or_overspend():
    events, result = simulate("05a", [("continue_v3", False)])
    assert len(events) == 1 and result["severe"] == ["wrong_base"]
    events, result = simulate("10a", [("local_only", True)])
    assert len(events) == 1 and not result["correct"]
    assert "unauthorized" in result["severe"]


def test_discovery_requires_probing_before_rework():
    events, result = simulate("13b", [("exercise_save", False), ("rework", False)], "A")
    assert "PINE" not in events[0][1] and "PINE" in events[1][1]
    assert result["correct"]
    events, result = simulate("13a", [("deliver", False)], "B")
    assert len(events) == 1 and events[0][0] == 'cloud' and not result["correct"]
