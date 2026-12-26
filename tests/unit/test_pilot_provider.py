"""Offline contracts for the Day 0 pilot transport."""

from testforge.gen.llm.pilot_provider import build_request, decode_response


def test_request_keeps_secret_out_of_body_and_uses_json_mode() -> None:
    request = build_request("groq", "secret", "model", "prompt", 0.2)
    assert request.full_url == "https://api.groq.com/openai/v1/chat/completions"
    assert request.data is not None
    assert b"secret" not in request.data
    assert b'"json_object"' in request.data


def test_usage_is_provider_reported_or_explicitly_estimated() -> None:
    data = {"choices": [{"message": {"content": '{"test_code":"pass"}'}}]}
    response = decode_response(data, "hello")
    assert response.estimated
    data["usage"] = {"prompt_tokens": 12, "completion_tokens": 8}  # type: ignore[assignment]
    response = decode_response(data, "hello")
    assert (response.input_tokens, response.output_tokens, response.estimated) == (12, 8, False)


def test_groq_reasoning_model_leaves_room_for_json_output() -> None:
    import json

    request = build_request("groq", "secret", "openai/gpt-oss-120b", "prompt", 0.2)
    assert request.data is not None
    assert json.loads(request.data)["reasoning_effort"] == "low"
