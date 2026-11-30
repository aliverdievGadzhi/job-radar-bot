from types import SimpleNamespace

import pytest

from src.llm.service import FALLBACK_BETA, ClaudeService, LLMError
from tests.conftest import RESUME, make_eval, make_job


class FakeMessages:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    async def parse(self, **kwargs):
        self.kwargs = kwargs
        return self.response

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


def fake_client(parse_resp=None, create_resp=None):
    messages = FakeMessages(parse_resp)
    beta_messages = FakeMessages(create_resp)
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=beta_messages))


def service(client):
    return ClaudeService("key", "claude-haiku-5-5", "claude-sonnet-5-5", client=client)


async def test_evaluate_uses_haiku_structured_output_and_cached_resume():
    from src.models import JobEvaluation

    resp = SimpleNamespace(stop_reason="end_turn", parsed_output=make_eval(9))
    client = fake_client(parse_resp=resp)
    result = await service(client).evaluate(make_job(), RESUME)
    assert result.score == 9
    kw = client.messages.kwargs
    assert kw["model"] == "claude-haiku-5-5"
    assert kw["output_format"] is JobEvaluation
    assert kw["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "Test Student" in kw["system"][0]["text"]
    assert "STRICT GROUNDING" in kw["system"][0]["text"]
    assert "Werkstudent Python" in kw["messages"][0]["content"]


async def test_evaluate_refusal_raises():
    client = fake_client(parse_resp=SimpleNamespace(stop_reason="refusal", parsed_output=None))
    with pytest.raises(LLMError):
        await service(client).evaluate(make_job(), RESUME)


async def test_letter_uses_sonnet_with_fallback_and_grounding():
    content = [SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text="Sehr geehrte ...")]
    client = fake_client(create_resp=SimpleNamespace(stop_reason="end_turn", content=content))
    letter = await service(client).write_letter(make_job(), RESUME, make_eval(), "de")
    assert letter == "Sehr geehrte ..."
    kw = client.beta.messages.kwargs
    assert kw["model"] == "claude-sonnet-5-5"
    assert kw["betas"] == [FALLBACK_BETA] and kw["fallbacks"] == "default"
    assert "German" in kw["messages"][0]["content"]
    assert "do NOT claim these" in kw["messages"][0]["content"] and "Docker" in kw["messages"][0]["content"]
    assert "Never invent" in kw["system"][0]["text"]


async def test_letter_refusal_raises():
    client = fake_client(create_resp=SimpleNamespace(stop_reason="refusal", content=[]))
    with pytest.raises(LLMError):
        await service(client).write_letter(make_job(), RESUME, make_eval(), "en")
