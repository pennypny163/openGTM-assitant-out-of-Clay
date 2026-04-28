"""
llm.py - Unified LLM client using OpenAI-compatible API.

Supports any OpenAI-compatible endpoint (e.g. ciciapi, one-api, etc.)
by configuring OPENAI_API_KEY and OPENAI_BASE_URL environment variables.
"""

from __future__ import annotations

import json
import logging
import os
import re
from typing import Optional

from openai import OpenAI

from . import DEFAULT_MODEL

logger = logging.getLogger(__name__)

# Map Gemini model names to OpenAI-compatible model names if needed
_MODEL_MAP = {
    "gemini-2.0-flash": "gemini-2.0-flash",
    "gemini-2.0-pro-exp": "gemini-2.0-pro-exp",
}


def _get_client(api_key: Optional[str] = None) -> OpenAI:
    """Create an OpenAI client pointing to the configured base URL."""
    key = (
        api_key
        or os.environ.get("OPENAI_API_KEY")
        or os.environ.get("GEMINI_API_KEY")
    )
    if not key:
        raise ValueError(
            "No API key found. Set OPENAI_API_KEY or GEMINI_API_KEY environment variable."
        )
    base_url = os.environ.get("OPENAI_BASE_URL", "https://api.ciciapi.com/v1")
    return OpenAI(api_key=key, base_url=base_url)


def _get_model() -> str:
    """Return the model name to use."""
    model = os.environ.get("GEMINI_MODEL") or os.environ.get("LLM_MODEL") or DEFAULT_MODEL
    return _MODEL_MAP.get(model, model)


def chat_completion(
    prompt: str,
    *,
    system_instruction: Optional[str] = None,
    temperature: float = 0.3,
    max_tokens: int = 8192,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    """
    Send a chat completion request and return the text response.

    Args:
        prompt: User message content
        system_instruction: Optional system message
        temperature: Sampling temperature
        max_tokens: Maximum output tokens
        api_key: API key override
        model: Model name override

    Returns:
        The assistant's text response
    """
    client = _get_client(api_key)
    used_model = model or _get_model()

    messages = []
    if system_instruction:
        messages.append({"role": "system", "content": system_instruction})
    messages.append({"role": "user", "content": prompt})

    response = client.chat.completions.create(
        model=used_model,
        messages=messages,
        temperature=temperature,
        max_tokens=max_tokens,
    )
    return response.choices[0].message.content or ""


def chat_completion_json(
    prompt: str,
    *,
    system_instruction: Optional[str] = None,
    temperature: float = 0.3,
    max_tokens: int = 8192,
    api_key: Optional[str] = None,
    model: Optional[str] = None,
) -> dict:
    """
    Send a chat completion request and parse the JSON response.

    Args:
        prompt: User message content (should ask for JSON output)
        system_instruction: Optional system message
        temperature: Sampling temperature
        max_tokens: Maximum output tokens
        api_key: API key override
        model: Model name override

    Returns:
        Parsed JSON dict from the response
    """
    text = chat_completion(
        prompt,
        system_instruction=system_instruction,
        temperature=temperature,
        max_tokens=max_tokens,
        api_key=api_key,
        model=model,
    )

    # Strip markdown code fences
    text = text.strip()
    if text.startswith("```json"):
        text = text[7:]
    if text.startswith("```"):
        text = text[3:]
    if text.endswith("```"):
        text = text[:-3]
    text = text.strip()

    try:
        return json.loads(text)
    except json.JSONDecodeError:
        # Try to extract JSON object or array from text
        match = re.search(r"[\{\[].*[\}\]]", text, re.DOTALL)
        if match:
            return json.loads(match.group(0))
        raise ValueError(f"Could not parse JSON from LLM response: {text[:200]}")
