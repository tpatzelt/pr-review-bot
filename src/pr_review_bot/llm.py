"""LLM integration with Ollama via LangChain.

Provides:
- Ollama chat model factory with configuration
- Retry/backoff for LLM calls
- Structured output helpers
- Error handling for Ollama unavailability
"""

from __future__ import annotations

import json
import time
from typing import Any, TypeVar

from langchain_ollama import ChatOllama
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser, StrOutputParser
from langchain_core.prompts import ChatPromptTemplate
from pydantic import BaseModel, ValidationError

from pr_review_bot.config import LLMConfig
from pr_review_bot.redaction import redact_secrets_simple


class LLMError(Exception):
    """Error during LLM operation."""

    def __init__(self, message: str, retryable: bool = False):
        super().__init__(message)
        self.retryable = retryable


class OllamaUnavailableError(LLMError):
    """Ollama service is unavailable."""

    def __init__(self, message: str = "Could not connect to Ollama"):
        super().__init__(message, retryable=True)


T = TypeVar("T", bound=BaseModel)


def create_chat_model(config: LLMConfig) -> BaseChatModel:
    """Create an Ollama chat model with the given configuration.

    Args:
        config: LLM configuration

    Returns:
        Configured ChatOllama instance
    """
    return ChatOllama(
        model=config.model,
        base_url=config.base_url,
        temperature=config.temperature,
        top_p=config.top_p,
        num_ctx=config.num_ctx,
        timeout=config.timeout,
    )


def invoke_with_retry(
    model: BaseChatModel,
    messages: list[BaseMessage],
    max_retries: int = 3,
    initial_delay: float = 1.0,
    max_delay: float = 30.0,
) -> AIMessage:
    """Invoke the model with retry and exponential backoff.

    Args:
        model: The chat model to invoke
        messages: Messages to send
        max_retries: Maximum number of retry attempts
        initial_delay: Initial delay between retries (seconds)
        max_delay: Maximum delay between retries (seconds)

    Returns:
        AI response message

    Raises:
        OllamaUnavailableError: If Ollama is not reachable after retries
        LLMError: For other LLM errors
    """
    delay = initial_delay
    last_error: Exception | None = None

    for attempt in range(max_retries + 1):
        try:
            response = model.invoke(messages)
            return response  # type: ignore

        except Exception as e:
            last_error = e
            error_str = str(e).lower()

            # Check if it's a connection error (Ollama unavailable)
            if any(
                indicator in error_str
                for indicator in [
                    "connection refused",
                    "connection error",
                    "timeout",
                    "unreachable",
                ]
            ):
                if attempt < max_retries:
                    time.sleep(delay)
                    delay = min(delay * 2, max_delay)
                    continue
                raise OllamaUnavailableError(
                    f"Could not connect to Ollama at {getattr(model, 'base_url', 'unknown')}: {e}"
                ) from e

            # Check for model not found
            if "model" in error_str and (
                "not found" in error_str or "does not exist" in error_str
            ):
                raise LLMError(
                    f"Model not found. Please pull the model first: ollama pull {getattr(model, 'model', 'unknown')}"
                ) from e

            # Other errors - might be transient
            if attempt < max_retries:
                time.sleep(delay)
                delay = min(delay * 2, max_delay)
                continue

            raise LLMError(f"LLM invocation failed: {e}") from e

    # Should not reach here, but just in case
    raise LLMError(f"LLM invocation failed after {max_retries} retries: {last_error}")


def invoke_for_json(
    model: BaseChatModel,
    messages: list[BaseMessage],
    schema: type[T] | None = None,
    max_retries: int = 3,
) -> dict[str, Any] | T:
    """Invoke the model and parse JSON response.

    Args:
        model: The chat model to invoke
        messages: Messages to send
        schema: Optional Pydantic model to validate against
        max_retries: Maximum number of retry attempts

    Returns:
        Parsed JSON dict or Pydantic model instance

    Raises:
        LLMError: If response cannot be parsed as valid JSON
    """
    response = invoke_with_retry(model, messages, max_retries)
    content = response.content

    if isinstance(content, str):
        # Try to extract JSON from the response
        json_str = _extract_json(content)

        try:
            data = json.loads(json_str)
        except json.JSONDecodeError as e:
            raise LLMError(f"Failed to parse JSON from LLM response: {e}") from e

        if schema is not None:
            try:
                return schema.model_validate(data)
            except ValidationError as e:
                raise LLMError(
                    f"LLM response does not match expected schema: {e}"
                ) from e

        return data

    raise LLMError(f"Unexpected response type from LLM: {type(content)}")


def _extract_json(text: str) -> str:
    """Extract JSON from text that may contain markdown code blocks.

    Handles:
    - Plain JSON
    - ```json ... ```
    - ``` ... ```
    - JSON with surrounding text
    """
    text = text.strip()

    # Try to find JSON in code blocks
    if "```" in text:
        # Find json code block
        start_markers = ["```json", "```JSON", "```"]
        for marker in start_markers:
            if marker in text:
                start_idx = text.find(marker) + len(marker)
                end_idx = text.find("```", start_idx)
                if end_idx > start_idx:
                    return text[start_idx:end_idx].strip()

    # Try to find JSON object or array directly
    # Find first { or [
    obj_start = text.find("{")
    arr_start = text.find("[")

    if obj_start == -1 and arr_start == -1:
        # No JSON found, return as-is and let json.loads fail
        return text

    # Use whichever comes first
    if arr_start == -1 or (obj_start != -1 and obj_start < arr_start):
        start = obj_start
        end_char = "}"
    else:
        start = arr_start
        end_char = "]"

    # Find matching closing brace/bracket
    depth = 0
    in_string = False
    escape_next = False

    for i, char in enumerate(text[start:], start):
        if escape_next:
            escape_next = False
            continue

        if char == "\\":
            escape_next = True
            continue

        if char == '"' and not escape_next:
            in_string = not in_string
            continue

        if in_string:
            continue

        if char in "{[":
            depth += 1
        elif char in "}]":
            depth -= 1
            if depth == 0:
                return text[start : i + 1]

    # No matching close found, return from start
    return text[start:]


def create_prompt_template(
    system_prompt: str,
    human_template: str,
) -> ChatPromptTemplate:
    """Create a chat prompt template with system and human messages.

    Args:
        system_prompt: The system message content
        human_template: The human message template with {variables}

    Returns:
        ChatPromptTemplate instance
    """
    return ChatPromptTemplate.from_messages(
        [
            ("system", system_prompt),
            ("human", human_template),
        ]
    )


def build_messages(
    system_prompt: str,
    user_content: str,
    context: str | None = None,
) -> list[BaseMessage]:
    """Build a list of messages for LLM invocation.

    Args:
        system_prompt: System prompt
        user_content: User message content
        context: Optional additional context to prepend to user message

    Returns:
        List of messages
    """
    messages: list[BaseMessage] = [
        SystemMessage(content=system_prompt),
    ]

    if context:
        user_content = f"Context:\n{context}\n\n---\n\n{user_content}"

    # Redact any secrets from the user content
    user_content = redact_secrets_simple(user_content)

    messages.append(HumanMessage(content=user_content))

    return messages


def estimate_tokens(text: str) -> int:
    """Rough estimate of token count for a string.

    Uses a simple heuristic of ~4 characters per token.
    This is a rough estimate - actual token count varies by model.
    """
    return len(text) // 4


def truncate_to_tokens(text: str, max_tokens: int) -> tuple[str, bool]:
    """Truncate text to approximately fit within token limit.

    Args:
        text: Text to truncate
        max_tokens: Maximum number of tokens

    Returns:
        Tuple of (truncated_text, was_truncated)
    """
    max_chars = max_tokens * 4
    if len(text) <= max_chars:
        return text, False

    # Try to truncate at a newline boundary
    truncated = text[:max_chars]
    last_newline = truncated.rfind("\n")
    if last_newline > max_chars * 0.8:  # Only use if we keep most of the content
        truncated = truncated[:last_newline]

    return truncated + "\n... (truncated)", True


def chunk_text(text: str, max_tokens: int, overlap_tokens: int = 100) -> list[str]:
    """Split text into chunks that fit within token limits.

    Args:
        text: Text to chunk
        max_tokens: Maximum tokens per chunk
        overlap_tokens: Overlap between chunks for context

    Returns:
        List of text chunks
    """
    max_chars = max_tokens * 4
    overlap_chars = overlap_tokens * 4

    if len(text) <= max_chars:
        return [text]

    chunks: list[str] = []
    start = 0

    while start < len(text):
        end = start + max_chars

        # Try to end at a newline
        if end < len(text):
            newline_pos = text.rfind("\n", start + max_chars // 2, end)
            if newline_pos > start:
                end = newline_pos + 1

        chunks.append(text[start:end])
        start = end - overlap_chars

        # Make sure we make progress
        if start <= chunks[-1].find(
            text[start : start + 100] if start + 100 < len(text) else text[start:]
        ):
            start = end

    return chunks


class LLMSession:
    """A session for managing LLM interactions with state.

    Provides a higher-level interface for multi-turn conversations
    and tracks usage statistics.
    """

    def __init__(self, config: LLMConfig):
        self.config = config
        self.model = create_chat_model(config)
        self.call_count = 0
        self.total_input_tokens = 0
        self.total_output_tokens = 0

    def invoke(
        self,
        system_prompt: str,
        user_content: str,
        context: str | None = None,
    ) -> str:
        """Invoke the model and return string response.

        Args:
            system_prompt: System prompt
            user_content: User message
            context: Optional context

        Returns:
            Response string
        """
        messages = build_messages(system_prompt, user_content, context)

        # Track estimated tokens
        input_text = system_prompt + user_content + (context or "")
        self.total_input_tokens += estimate_tokens(input_text)

        response = invoke_with_retry(self.model, messages, self.config.max_retries)
        self.call_count += 1

        content = str(response.content)
        self.total_output_tokens += estimate_tokens(content)

        return content

    def invoke_json(
        self,
        system_prompt: str,
        user_content: str,
        schema: type[T] | None = None,
        context: str | None = None,
    ) -> dict[str, Any] | T:
        """Invoke the model and parse JSON response.

        Args:
            system_prompt: System prompt
            user_content: User message
            schema: Optional Pydantic model to validate against
            context: Optional context

        Returns:
            Parsed JSON dict or Pydantic model instance
        """
        messages = build_messages(system_prompt, user_content, context)

        # Track estimated tokens
        input_text = system_prompt + user_content + (context or "")
        self.total_input_tokens += estimate_tokens(input_text)

        result = invoke_for_json(self.model, messages, schema, self.config.max_retries)
        self.call_count += 1

        return result

    def get_stats(self) -> dict[str, Any]:
        """Get usage statistics for this session."""
        return {
            "call_count": self.call_count,
            "estimated_input_tokens": self.total_input_tokens,
            "estimated_output_tokens": self.total_output_tokens,
            "estimated_total_tokens": self.total_input_tokens
            + self.total_output_tokens,
        }
