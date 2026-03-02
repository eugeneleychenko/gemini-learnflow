"""
Gemini interleaved text + image client for Mythweaver.

Uses the `google-genai` SDK (NOT the deprecated google-generativeai).
Model: gemini-2.5-flash-preview-05-20 (supports responseModalities: ["TEXT","IMAGE"]).

Key facts:
  - Interleaved output is standard REST, NOT the Live API / WebSocket.
  - Each generated image costs ~1,290 tokens — budget accordingly.
  - Realistic human faces are aggressively filtered; design prompts around
    illustrated / non-photorealistic art styles.
"""
from __future__ import annotations

import asyncio
import base64
import logging
import os
from typing import Any

from google import genai
from google.genai import types

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Model selection
# ---------------------------------------------------------------------------
# gemini-2.5-flash-preview-05-20 is the GA model that supports interleaved
# text + image generation via responseModalities.
INTERLEAVED_MODEL = "gemini-2.5-flash-preview-05-20"


def _build_client() -> genai.Client:
    """Build an authenticated Gemini client from env var."""
    api_key = os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY")
    if not api_key:
        raise EnvironmentError(
            "Set GEMINI_API_KEY (or GOOGLE_API_KEY) before running Mythweaver."
        )
    return genai.Client(api_key=api_key)


# ---------------------------------------------------------------------------
# Parsed response
# ---------------------------------------------------------------------------

class InterleavedBlock:
    """One block in an interleaved response — either text or raw image bytes."""

    def __init__(self, *, text: str | None = None, image_bytes: bytes | None = None,
                 mime_type: str = "image/png"):
        self.text = text
        self.image_bytes = image_bytes
        self.mime_type = mime_type

    @property
    def is_text(self) -> bool:
        return self.text is not None

    @property
    def is_image(self) -> bool:
        return self.image_bytes is not None

    def __repr__(self) -> str:
        if self.is_text:
            preview = (self.text or "")[:60].replace("\n", " ")
            return f"<TextBlock {preview!r}>"
        return f"<ImageBlock {len(self.image_bytes or b'')} bytes>"


class InterleavedResponse:
    """Parsed output from one Gemini call: ordered list of text/image blocks."""

    def __init__(self, blocks: list[InterleavedBlock]):
        self.blocks = blocks

    @property
    def text_blocks(self) -> list[InterleavedBlock]:
        return [b for b in self.blocks if b.is_text]

    @property
    def image_blocks(self) -> list[InterleavedBlock]:
        return [b for b in self.blocks if b.is_image]

    def full_text(self) -> str:
        return "\n\n".join(b.text or "" for b in self.text_blocks)


# ---------------------------------------------------------------------------
# Core client
# ---------------------------------------------------------------------------

class GeminiInterleavedClient:
    """
    Wraps the google-genai SDK for interleaved text + image generation.

    Usage:
        client = GeminiInterleavedClient()
        response = await client.generate(prompt="Tell me a story with pictures")
        for block in response.blocks:
            if block.is_text: ...
            if block.is_image: ...
    """

    def __init__(self):
        self._client = _build_client()
        self._model = INTERLEAVED_MODEL

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    async def generate(
        self,
        prompt: str,
        history: list[dict[str, Any]] | None = None,
        system_instruction: str | None = None,
    ) -> InterleavedResponse:
        """
        Send a prompt and receive an interleaved text + image response.

        Args:
            prompt: The user's message / story beat.
            history: Optional list of prior turns for multi-turn context.
                     Each entry: {"role": "user"|"model", "parts": [{"text": "..."}]}
            system_instruction: Optional system-level instruction.

        Returns:
            InterleavedResponse with ordered list of text and image blocks.
        """
        contents = self._build_contents(prompt, history)
        config = self._build_config(system_instruction)

        logger.info("Calling Gemini %s with %d content turn(s)", self._model, len(contents))

        # Run synchronous SDK call in thread pool to stay non-blocking
        response = await asyncio.get_event_loop().run_in_executor(
            None,
            lambda: self._client.models.generate_content(
                model=self._model,
                contents=contents,
                config=config,
            ),
        )

        return self._parse_response(response)

    # -----------------------------------------------------------------------
    # Private helpers
    # -----------------------------------------------------------------------

    def _build_contents(
        self,
        prompt: str,
        history: list[dict[str, Any]] | None,
    ) -> list[types.Content]:
        """Build the contents list from optional history + current prompt."""
        contents: list[types.Content] = []

        if history:
            for turn in history:
                role = turn.get("role", "user")
                parts_raw = turn.get("parts", [])
                parts = [
                    types.Part.from_text(text=p["text"])
                    for p in parts_raw
                    if "text" in p
                ]
                if parts:
                    contents.append(types.Content(role=role, parts=parts))

        # Add the current user prompt
        contents.append(
            types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
        )
        return contents

    def _build_config(self, system_instruction: str | None) -> types.GenerateContentConfig:
        """Build generation config requesting both TEXT and IMAGE modalities."""
        kwargs: dict[str, Any] = {
            "response_modalities": ["TEXT", "IMAGE"],
            "temperature": 1.0,
            "top_p": 0.95,
        }
        if system_instruction:
            kwargs["system_instruction"] = system_instruction
        return types.GenerateContentConfig(**kwargs)

    def _parse_response(self, response: Any) -> InterleavedResponse:
        """
        Walk the Gemini response parts and extract text + image blocks in order.

        The SDK exposes `response.candidates[0].content.parts` where each Part
        has either `.text` or `.inline_data` (image bytes + mime_type).
        """
        blocks: list[InterleavedBlock] = []

        try:
            candidates = response.candidates or []
            if not candidates:
                logger.warning("Gemini returned no candidates")
                return InterleavedResponse(blocks)

            parts = candidates[0].content.parts or []
            for part in parts:
                if part.text:
                    blocks.append(InterleavedBlock(text=part.text))
                elif part.inline_data:
                    raw: bytes = part.inline_data.data
                    mime: str = part.inline_data.mime_type or "image/png"
                    # Data may arrive as base64 string or raw bytes depending on SDK version
                    if isinstance(raw, str):
                        raw = base64.b64decode(raw)
                    blocks.append(InterleavedBlock(image_bytes=raw, mime_type=mime))
                else:
                    logger.debug("Skipping unknown part type: %s", type(part))

        except Exception as exc:
            logger.error("Error parsing Gemini response: %s", exc, exc_info=True)

        logger.info(
            "Parsed %d blocks (%d text, %d images)",
            len(blocks),
            sum(1 for b in blocks if b.is_text),
            sum(1 for b in blocks if b.is_image),
        )
        return InterleavedResponse(blocks)
