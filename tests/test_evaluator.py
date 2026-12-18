import pytest

from shibaclaw.helpers.evaluator import evaluate_response
from shibaclaw.thinkers.base import GenerationSettings, LLMResponse, Thinker, ToolCallRequest


class _EvaluatorRecordingProvider(Thinker):
    def __init__(self, response: LLMResponse):
        super().__init__()
        self.response = response
        self.calls: list[dict] = []
        self.generation = GenerationSettings(reasoning_effort="high")

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        return self.response

    def get_default_model(self) -> str:
        return "test-model"


@pytest.mark.asyncio
async def test_evaluate_response_disables_configured_reasoning():
    provider = _EvaluatorRecordingProvider(
        LLMResponse(
            content=None,
            tool_calls=[
                ToolCallRequest(
                    id="eval-1",
                    name="evaluate_notification",
                    arguments={"should_notify": False, "reason": "Routine heartbeat"},
                )
            ],
        )
    )

    result = await evaluate_response(
        response="All good",
        task_context="Heartbeat check",
        provider=provider,
        model="test-model",
    )

    assert result is False
    assert provider.generation.reasoning_effort == "high"
    assert provider.calls[0]["max_tokens"] == 256
    assert provider.calls[0]["reasoning_effort"] is None
