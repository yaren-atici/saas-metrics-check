import pytest

from metrics_check import ai_eval, stripe_source

# no real network here, the stripe pages are faked so paging can be tested


def test_live_keys_are_refused(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", "sk_live_abc")
    with pytest.raises(SystemExit):
        stripe_source.get_key()


def test_missing_key_is_refused(monkeypatch):
    monkeypatch.delenv("STRIPE_API_KEY", raising=False)
    with pytest.raises(SystemExit):
        stripe_source.get_key()


def test_test_key_is_accepted(monkeypatch):
    monkeypatch.setenv("STRIPE_API_KEY", "sk_test_abc")
    assert stripe_source.get_key() == "sk_test_abc"


def test_paging_follows_starting_after(monkeypatch):
    pages = {
        None: {"data": [{"id": "a"}, {"id": "b"}], "has_more": True},
        "b": {"data": [{"id": "c"}], "has_more": False},
    }
    calls = []

    def fake_page(key, path, params):
        calls.append(dict(params))
        return pages[params.get("starting_after")]

    monkeypatch.setattr(stripe_source, "fetch_page", fake_page)
    rows = stripe_source.fetch_all("sk_test_x", "charges", {})
    assert [r["id"] for r in rows] == ["a", "b", "c"]
    assert calls[0]["limit"] == 100
    assert calls[1]["starting_after"] == "b"


def test_numbers_are_read_from_text():
    assert ai_eval.to_number("$1,234.50") == 1234.5
    assert ai_eval.to_number("12.5%") == 12.5
    assert ai_eval.to_number(7) == 7.0
    assert ai_eval.to_number("about a thousand") is None


def test_scoring():
    questions = [
        {"id": "q1", "answer": 1000.0, "kind": "money"},
        {"id": "q2", "answer": 5, "kind": "count"},
        {"id": "q3", "answer": 10.0, "kind": "percent"},
        {"id": "q4", "answer": 50.0, "kind": "money"},
    ]
    answers = {"q1": "1004", "q2": 6, "q3": "10.1%"}
    rows, right = ai_eval.score(questions, answers)
    assert [r["right"] for r in rows] == [True, False, True, False]
    assert right == 2
