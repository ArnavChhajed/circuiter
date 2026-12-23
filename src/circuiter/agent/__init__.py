"""Day 3: Provider-agnostic LLM agent loop, sandboxed execution, and plain-English explainer."""

from circuiter.agent.explainer import explain_circuit_markdown
from circuiter.agent.loop import AgentAttempt, AgentRunResult, CircuitAgent
from circuiter.agent.providers import (
    AnthropicProvider,
    DemoProvider,
    GeminiProvider,
    LLMMessage,
    LLMProvider,
    LLMResponse,
    OpenAIProvider,
    create_provider,
)
from circuiter.agent.sandbox import SandboxError, execute_builder_code, extract_python_code

__all__ = [
    "AgentAttempt",
    "AgentRunResult",
    "AnthropicProvider",
    "CircuitAgent",
    "DemoProvider",
    "GeminiProvider",
    "LLMMessage",
    "LLMProvider",
    "LLMResponse",
    "OpenAIProvider",
    "SandboxError",
    "create_provider",
    "execute_builder_code",
    "explain_circuit_markdown",
    "extract_python_code",
]
