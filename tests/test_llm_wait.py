import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from guetteur.config import Config, load_config
from guetteur.llm.client import LLMClient
from guetteur.llm.extract import extract_document
from guetteur.llm.summarise import summarise_text
from guetteur.llm.translate import translate_text


@pytest.mark.parametrize("workflow", ["summary", "translate", "extract"])
def test_wait_between_llm_requests(monkeypatch, tmp_path, workflow):
    events = []
    responses = iter(
        [json.dumps({"entities": [], "relations": []})] * 2
        if workflow == "extract"
        else ["invalid", json.dumps({"summary": "translated"})]
    )

    def create(**kwargs):
        events.append("request")
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=next(responses)))])

    monkeypatch.setattr("guetteur.llm.client.time.sleep", lambda seconds: events.append(seconds))
    cfg = Config(TIME_WAIT_SEC=2.5, llm_log=str(tmp_path / "llm.jsonl"),
                 tasks={"extract": {"max_input_chars": 4}})
    fake = SimpleNamespace(chat=SimpleNamespace(completions=SimpleNamespace(create=create)))
    llm = LLMClient(cfg, "extract" if workflow == "extract" else "summary", fake)

    if workflow == "extract":
        extract_document(llm, "title", "abcdefg")
    elif workflow == "summary":
        summarise_text(llm, "title", "text")
    else:
        translate_text(llm, {"summary": "text"}, "fr")

    assert events == ["request", 2.5, "request"]


def test_wait_configuration(tmp_path):
    path = tmp_path / "config.yaml"
    path.write_text("TIME_WAIT_SEC: 3.5\n")
    assert load_config(path).TIME_WAIT_SEC == 3.5
    assert Config().TIME_WAIT_SEC == 0
    with pytest.raises(ValidationError):
        Config(TIME_WAIT_SEC=-1)