import json

import httpx
import pytest
from runsentry_provider import GenerationRequest, Message, OpenAICompatibleProvider, ProviderError


@pytest.mark.asyncio
async def test_openai_compatible_provider_uses_structured_output() -> None:
    captured = {}

    async def handler(request: httpx.Request) -> httpx.Response:
        captured.update(json.loads(request.content))
        return httpx.Response(
            200,
            json={
                "id": "response-1",
                "model": "local",
                "choices": [{"message": {"content": "{}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 3, "completion_tokens": 1},
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(base_url="http://model/v1", client=client)
        result = await provider.generate(
            GenerationRequest(
                model="local",
                messages=(Message(role="user", content="test"),),
                response_schema={"type": "object"},
            )
        )
    assert captured["response_format"]["type"] == "json_schema"
    assert result.input_tokens == 3


@pytest.mark.asyncio
async def test_provider_hides_sensitive_error_details() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(401, text="secret provider response")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(
            base_url="http://model/v1", api_key="secret", client=client
        )
        with pytest.raises(ProviderError) as caught:
            await provider.generate(
                GenerationRequest(model="local", messages=(Message(role="user", content="test"),))
            )
    assert "secret" not in str(caught.value)


@pytest.mark.asyncio
async def test_provider_normalizes_timeout_without_leaking_details() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("secret upstream timeout body", request=request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(base_url="http://model/v1", client=client)
        with pytest.raises(ProviderError) as caught:
            await provider.generate(
                GenerationRequest(model="local", messages=(Message(role="user", content="test"),))
            )
    assert str(caught.value) == "generation request failed: ReadTimeout"


@pytest.mark.asyncio
async def test_provider_normalizes_rate_limit_without_leaking_response() -> None:
    async def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="secret hosted-provider limit detail")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        provider = OpenAICompatibleProvider(base_url="http://model/v1", client=client)
        with pytest.raises(ProviderError) as caught:
            await provider.generate(
                GenerationRequest(model="local", messages=(Message(role="user", content="test"),))
            )
    assert str(caught.value) == "generation request failed: HTTPStatusError"
