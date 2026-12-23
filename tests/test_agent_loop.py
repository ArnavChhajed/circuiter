"""Tests for Day 3: LLM providers, AST sandbox security, ERC/DRC auto-fix loop, edit-with-diff, and explainer."""

from __future__ import annotations

from pathlib import Path

import httpx
import pytest

from circuiter import CircuitAgent, CircuitBuilder, create_provider, explain_circuit_markdown
from circuiter.agent import (
    AnthropicProvider,
    DemoProvider,
    GeminiProvider,
    LLMMessage,
    LLMResponse,
    OpenAIProvider,
    SandboxError,
    execute_builder_code,
)
from circuiter.cli import main as cli_main


def test_sandbox_blocks_imports_dunders_and_forbidden_calls() -> None:
    with pytest.raises(SandboxError, match="Imports"):
        execute_builder_code("import os\nos.system('echo hi')")

    with pytest.raises(SandboxError, match="Dunder"):
        execute_builder_code("x = ().__class__.__mro__")

    with pytest.raises(SandboxError, match="forbidden"):
        execute_builder_code("open('/etc/passwd').read()")

    with pytest.raises(SandboxError, match="While"):
        execute_builder_code("while True:\n    pass")

    with pytest.raises(SandboxError, match="Exponentiation"):
        execute_builder_code("x = 9 ** 9")


def test_provider_adapters_with_mocked_http() -> None:
    def _openai_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": "```python\nx = 1\n```"}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5},
            },
        )

    oa = OpenAIProvider(
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(_openai_handler)),
    )
    r_oa = oa.generate([LLMMessage(role="user", content="hi")])
    assert r_oa.provider == "openai" and "x = 1" in r_oa.content and r_oa.input_tokens == 10

    def _anthropic_handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/v1/messages")
        return httpx.Response(
            200,
            json={
                "content": [{"type": "text", "text": "```python\ny = 2\n```"}],
                "usage": {"input_tokens": 12, "output_tokens": 6},
            },
        )

    an = AnthropicProvider(
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(_anthropic_handler)),
    )
    r_an = an.generate([LLMMessage(role="system", content="sys"), LLMMessage(role="user", content="hi")])
    assert r_an.provider == "anthropic" and "y = 2" in r_an.content and r_an.output_tokens == 6

    def _gemini_handler(request: httpx.Request) -> httpx.Response:
        assert ":generateContent" in request.url.path
        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": "```python\nz = 3\n```"}]}}],
                "usageMetadata": {"promptTokenCount": 8, "candidatesTokenCount": 4},
            },
        )

    gm = GeminiProvider(
        api_key="test-key",
        http_client=httpx.Client(transport=httpx.MockTransport(_gemini_handler)),
    )
    r_gm = gm.generate([LLMMessage(role="user", content="hi")])
    assert r_gm.provider == "gemini" and "z = 3" in r_gm.content and r_gm.input_tokens == 8


def test_agent_auto_fix_recovers_from_bad_first_attempt(tmp_path: Path) -> None:
    """First attempt fails (unknown verified part), second attempt fixes it and passes real kicad-cli ERC."""

    class FlakyProvider:
        provider_name = "mock-flaky"
        model = "flaky-1"

        def __init__(self) -> None:
            self.calls = 0

        def generate(self, messages: list[LLMMessage], *, temperature: float = 0.2) -> LLMResponse:
            self.calls += 1
            if self.calls == 1:
                return LLMResponse(
                    content='```python\nb = CircuitBuilder("bad")\nb.add_verified_part("U1", "nonexistent_chip")\nir = b.build()\n```',
                    provider=self.provider_name,
                    model=self.model,
                )
            # Second attempt receives the error feedback and produces a clean board
            assert any("nonexistent_chip" in m.content for m in messages if m.role == "user")
            return DemoProvider().generate([LLMMessage(role="user", content="3.3V USB-C power board with LED")])

    provider = FlakyProvider()
    agent = CircuitAgent(provider=provider)
    res = agent.design("3.3V USB-C power board with LED", tmp_path / "autofix_out", max_attempts=3)

    assert res.succeeded is True
    assert len(res.attempts) == 2
    assert res.attempts[0].succeeded is False and res.attempts[0].error is not None
    assert res.attempts[1].succeeded is True
    assert res.ir is not None
    assert Path(res.explanation_path).exists()
    assert Path(res.code_path).exists()
    assert "How Power Flows" in res.explanation_md
    assert "Parts Chosen & Why" in res.explanation_md


def test_demo_agent_design_and_edit_with_hardware_diff_and_cli(tmp_path: Path) -> None:
    # 1. Design an ESP32-C3 + BME280 sensor board via CLI `circuiter design`
    design_dir = tmp_path / "esp32_design"
    rc = cli_main(
        [
            "design",
            "ESP32-C3 Wi-Fi board with BME280 temperature sensor",
            "-o",
            str(design_dir),
            "--provider",
            "demo",
        ]
    )
    assert rc == 0
    ir_files = list(design_dir.glob("*.circuiter.json"))
    assert len(ir_files) == 1
    assert (design_dir / "EXPLANATION.md").exists()

    # 2. Edit the generated board via CLI `circuiter edit` to add a green status LED
    # First verify in-place overwrite is rejected
    assert cli_main(["edit", str(ir_files[0]), "Add a green status LED", "-o", str(design_dir), "--provider", "demo"]) == 1

    edit_dir = tmp_path / "esp32_edited"
    rc_edit = cli_main(
        [
            "edit",
            str(ir_files[0]),
            "Add a green 3.3V status LED indicator",
            "-o",
            str(edit_dir),
            "--provider",
            "demo",
        ]
    )
    assert rc_edit == 0
    explanation = (edit_dir / "EXPLANATION.md").read_text(encoding="utf-8")
    assert "What Changed (Hardware Diff)" in explanation
    assert "D_STATUS" in explanation
    assert "R_STATUS" in explanation

    # 3. Edit the board that already has a status LED to add a reset button -> must wire to ESP_EN
    edited_ir_file = next(edit_dir.glob("*.circuiter.json"))
    reset_dir = tmp_path / "esp32_reset"
    rc_reset = cli_main(
        [
            "edit",
            str(edited_ir_file),
            "Add a reset push-button",
            "-o",
            str(reset_dir),
            "--provider",
            "demo",
        ]
    )
    assert rc_reset == 0
    reset_ir_text = next(reset_dir.glob("*.circuiter.json")).read_text(encoding="utf-8")
    assert "SW_RST" in reset_ir_text
    assert "ESP_EN" in reset_ir_text


def test_gemini_error_does_not_leak_api_key() -> None:
    secret = "SUPER_SECRET_GEMINI_KEY_12345"

    def _err_handler(request: httpx.Request) -> httpx.Response:
        assert request.headers.get("x-goog-api-key") == secret
        assert secret not in str(request.url)
        return httpx.Response(403, json={"error": "forbidden"})

    gm = GeminiProvider(
        api_key=secret,
        http_client=httpx.Client(transport=httpx.MockTransport(_err_handler)),
    )
    with pytest.raises(RuntimeError) as exc_info:
        gm.generate([LLMMessage(role="user", content="hi")])
    assert secret not in str(exc_info.value)

