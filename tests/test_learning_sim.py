"""Classifier learning simulation: labelled examples, adaptation, export, voice trigger."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

import classifier_learning  # type: ignore
import jarvis_classifier as jc  # type: ignore


@pytest.fixture(autouse=True)
def _isolated_db(tmp_path, monkeypatch):
    monkeypatch.setattr(classifier_learning, "DB_PATH", tmp_path / "learning.db")
    monkeypatch.setattr(jc, "_STATE_PATH", tmp_path / "conf.json")


def test_taught_label_overrides_the_rules():
    query = "play the quarterly numbers for me"
    before = jc.classify(query, remember=False)
    label = "general" if before.category != "general" else "realtime"
    jc.teach(query, before.category, label, user_id="u1")
    after = jc.classify(query, remember=False)
    assert after.category == label
    assert after.source == "learned"
    # nearly identical wording is matched too
    assert jc.classify("Hey Shadow, play the quarterly numbers for me please", remember=False).category == label


def test_feedback_moves_the_confidence_meter():
    m0 = jc._meter("automation")
    jc.teach("open youtube", "automation", "automation", user_id="u1")
    assert jc._meter("automation") > m0
    jc.teach("open the window report", "automation", "general", user_id="u1")
    assert jc._meter("automation") < m0 + 0.02


def test_stats_and_export_are_per_account():
    jc.teach("open youtube", "automation", "automation", user_id="u1")
    jc.teach("who is the president", "general", "realtime", user_id="u1")
    jc.teach("open spotify", "automation", "automation", user_id="u2")
    s = classifier_learning.stats("u1")
    assert s["total"] == 2 and s["correct"] == 1 and s["corrections"] == 1
    lines = list(classifier_learning.export_examples("u1"))
    assert len(lines) == 2
    assert {json.loads(x)["label"] for x in lines} == {"automation", "realtime"}
    assert classifier_learning.clear("u1") == 2
    assert classifier_learning.stats("u2")["total"] == 1


def test_unknown_labels_are_refused():
    with pytest.raises(ValueError):
        jc.teach("open youtube", "automation", "image", user_id="u1")


def test_api_round_trip():
    import server  # type: ignore

    c = TestClient(server.app)
    pred = c.post("/api/classifier/learning/predict", json={"queries": ["open youtube", "open youtube", "  ", "who was akbar?"]})
    assert pred.status_code == 200
    items = pred.json()["items"]
    assert [i["query"] for i in items] == ["open youtube", "who was akbar?"]
    fb = c.post("/api/classifier/learning/feedback", json={
        "session_id": "sim-test",
        "items": [{"query": "open youtube", "predicted": items[0]["category"], "label": "automation"}],
    })
    assert fb.status_code == 200 and fb.json()["saved"] == 1
    assert c.get("/api/classifier/learning/stats").json()["total"] == 1
    export = c.get("/api/classifier/learning/export")
    assert export.status_code == 200 and "open youtube" in export.text
    bad = c.post("/api/classifier/learning/feedback", json={"items": [{"query": "x", "predicted": "general", "label": "nonsense"}]})
    assert bad.status_code == 422


def test_voice_phrases_open_the_simulation():
    import Nexus.manager as m  # type: ignore

    rx: re.Pattern = m._LEARNING_SIM_RE
    for phrase in ("run learning sim", "Shadow run learning sim", "hey shadow, run the learning simulation.",
                   "start classifier training", "open learning sim please"):
        assert rx.match(phrase), phrase
    for phrase in ("start learning spanish", "run training", "what is a learning sim"):
        assert not rx.match(phrase), phrase
