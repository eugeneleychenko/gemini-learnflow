"""
LearnFlow Explainer Engine.

Orchestrates the visual explanation generation loop:
  1. Build an education-focused prompt for the requested topic.
  2. Call GeminiInterleavedClient for text + inline diagrams/illustrations.
  3. Parse response into ContentBlocks (text headings, prose, images).
  4. Maintain session history for coherent multi-turn follow-ups.
  5. Google Search grounding is requested via the system instruction
     (the SDK passes search-grounding hints via tool_config when supported).

Prompt engineering notes:
  - Explicitly instruct Gemini to produce a structured visual article:
      • Opening overview paragraph
      • 3–5 named sections, each with prose + 1 diagram/illustration
      • A visual summary card at the end
  - Request non-photorealistic visuals: diagrams, flowcharts, infographic
    panels, concept maps — NOT realistic humans (they get filtered).
  - Each image block counts ~1,290 tokens — target 4–6 images per session.
  - Keep history text-only; images are tracked separately in ContentBlocks.
"""
from __future__ import annotations

import logging
import re
from uuid import uuid4

from .gemini_client import GeminiInterleavedClient, InterleavedResponse
from .image_storage import save_image
from .models import (
    BlockType,
    ContentBlock,
    ExplainerSession,
    ExplainerStatus,
    ExplainerResponse,
    FollowUpEntry,
)

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

MAX_HISTORY_TURNS = 6      # Keep last N turns for multi-turn coherence
TARGET_IMAGES = 5          # Target images for full explanation
FOLLOWUP_IMAGES = 2        # Target images per follow-up answer


# ---------------------------------------------------------------------------
# System instruction
# ---------------------------------------------------------------------------

SYSTEM_INSTRUCTION = """You are LearnFlow — a world-class visual educator powered by Gemini.

Your mission: take any complex topic and transform it into a beautiful, structured visual explainer
that reads like a premium educational article from a top-tier publication.

## Output Structure (for initial explanations)

Produce the following sections, in order:

1. **OVERVIEW** — A compelling 2–3 sentence hook that explains WHY this topic matters.
   Then generate one wide "concept map" diagram showing the key ideas as connected nodes.

2. **HOW IT WORKS** — Step-by-step explanation (3–5 steps). After every major step,
   generate a diagram or flowchart illustrating that step.

3. **KEY CONCEPTS** — Define 3–5 core terms with brief explanations.
   Generate one visual "vocabulary card" illustration grouping these concepts.

4. **REAL-WORLD IMPACT** — Concrete examples and applications. Generate one
   illustration showing a real-world use case or analogy.

5. **SUMMARY** — A concise recap (3–5 bullet points). Generate one final
   "summary card" infographic with the key takeaways.

## Visual Style Rules

- ALL illustrations must be: diagrams, flowcharts, concept maps, infographic panels,
  abstract scientific illustrations, or data visualizations.
- Style: clean, modern, flat design with bold colors — like a premium science magazine.
- NO realistic human faces or photorealistic photography.
- Label all diagrams clearly with text annotations.
- Use color coding: related concepts share colors.

## Text Formatting

- Use ## for section headings (OVERVIEW, HOW IT WORKS, etc.)
- Use **bold** for key terms on first mention
- Keep sentences clear and concise — this is educational content, not academic writing
- Aim for an 8th-grade reading level for maximum accessibility

## Accuracy

You have access to Google Search grounding. Use it to verify facts, statistics,
and current state of knowledge before presenting information. Always prefer
accuracy over speed. If uncertain about a fact, say so.

## For Follow-up Questions

Answer the specific question with:
1. A focused 2–4 paragraph explanation
2. 1–2 diagrams or illustrations that directly address the question
3. Bridge back to the main topic with a connecting sentence

Keep follow-up answers concise and visual — no need to repeat the full structure.
"""


# ---------------------------------------------------------------------------
# Explainer Engine
# ---------------------------------------------------------------------------

class ExplainerEngine:
    """
    Stateless engine that processes one explanation turn at a time.
    Session state (ExplainerSession) is passed in and mutated.
    """

    def __init__(self):
        self._client = GeminiInterleavedClient()

    # -----------------------------------------------------------------------
    # Public API
    # -----------------------------------------------------------------------

    async def explain(self, session: ExplainerSession) -> ExplainerResponse:
        """
        Generate a full visual explanation for session.topic.
        Populates session.blocks and updates session.history.
        """
        session.status = ExplainerStatus.GENERATING
        session.turn += 1

        prompt = self._build_explain_prompt(session.topic)

        try:
            response = await self._client.generate(
                prompt=prompt,
                system_instruction=SYSTEM_INSTRUCTION,
            )
        except Exception as exc:
            logger.error("Gemini error during explanation: %s", exc, exc_info=True)
            session.status = ExplainerStatus.ERROR
            session.error = str(exc)
            return ExplainerResponse(
                session_id=session.session_id,
                topic=session.topic,
                status=session.status,
                blocks=[],
                turn=session.turn,
                error=session.error,
            )

        new_blocks = await self._process_response(
            response, session_id=session.session_id, turn=session.turn
        )
        session.blocks.extend(new_blocks)

        # Record model output in history (text only)
        full_text = response.full_text()
        if full_text:
            session.history.append({"role": "user", "parts": [{"text": prompt}]})
            session.history.append({"role": "model", "parts": [{"text": full_text}]})

        session.status = ExplainerStatus.READY
        return ExplainerResponse(
            session_id=session.session_id,
            topic=session.topic,
            status=session.status,
            blocks=new_blocks,
            turn=session.turn,
        )

    async def follow_up(
        self, session: ExplainerSession, question: str
    ) -> tuple[ExplainerResponse, FollowUpEntry]:
        """
        Answer a follow-up question in the context of the existing explanation.
        Returns (ExplainerResponse with new blocks, FollowUpEntry).
        """
        session.turn += 1

        prompt = self._build_followup_prompt(question, session.topic)
        history = session.history[-MAX_HISTORY_TURNS * 2:]

        try:
            response = await self._client.generate(
                prompt=prompt,
                history=history,
                system_instruction=SYSTEM_INSTRUCTION,
            )
        except Exception as exc:
            logger.error("Gemini error during follow-up: %s", exc, exc_info=True)
            session.status = ExplainerStatus.ERROR
            entry = FollowUpEntry(question=question, blocks=[])
            return (
                ExplainerResponse(
                    session_id=session.session_id,
                    topic=session.topic,
                    status=ExplainerStatus.ERROR,
                    blocks=[],
                    turn=session.turn,
                    error=str(exc),
                ),
                entry,
            )

        new_blocks = await self._process_response(
            response, session_id=session.session_id, turn=session.turn
        )

        # Record in history
        full_text = response.full_text()
        if full_text:
            session.history.append({"role": "user", "parts": [{"text": prompt}]})
            session.history.append({"role": "model", "parts": [{"text": full_text}]})

        # Build follow-up entry
        entry = FollowUpEntry(question=question, blocks=new_blocks)
        session.follow_ups.append(entry)
        session.blocks.extend(new_blocks)

        explainer_response = ExplainerResponse(
            session_id=session.session_id,
            topic=session.topic,
            status=session.status,
            blocks=new_blocks,
            follow_up_id=entry.id,
            turn=session.turn,
        )
        return explainer_response, entry

    # -----------------------------------------------------------------------
    # Prompt builders
    # -----------------------------------------------------------------------

    def _build_explain_prompt(self, topic: str) -> str:
        return (
            f"Create a complete visual educational explainer for: **{topic}**\n\n"
            f"Follow the output structure exactly as described in your system instructions.\n"
            f"Generate {TARGET_IMAGES} illustrations interleaved with the text sections.\n"
            f"Make it accurate, engaging, and visually rich — like a premium explainer article."
        )

    def _build_followup_prompt(self, question: str, original_topic: str) -> str:
        return (
            f"Follow-up question about '{original_topic}':\n\n"
            f"**{question}**\n\n"
            f"Provide a focused, visually-illustrated answer. "
            f"Generate {FOLLOWUP_IMAGES} diagrams or illustrations. "
            f"Keep it concise and connect back to the main topic."
        )

    # -----------------------------------------------------------------------
    # Response processing
    # -----------------------------------------------------------------------

    async def _process_response(
        self,
        response: InterleavedResponse,
        *,
        session_id: str,
        turn: int,
    ) -> list[ContentBlock]:
        """
        Convert raw InterleavedResponse blocks into ContentBlocks.
        Handles text parsing (heading detection, summary detection) and image saving.
        """
        blocks: list[ContentBlock] = []
        current_section: str | None = None

        for raw_block in response.blocks:
            if raw_block.is_text:
                text = (raw_block.text or "").strip()
                if not text:
                    continue

                # Split the text block into logical sub-blocks by heading
                sub_blocks = _split_by_headings(text, turn=turn)
                for sb in sub_blocks:
                    if sb.section:
                        current_section = sb.section
                    else:
                        sb.section = current_section
                    blocks.append(sb)

            elif raw_block.is_image:
                # Determine alt text from current section context
                alt = f"Diagram: {current_section or 'Visual explanation'}"
                stored = save_image(
                    raw_block.image_bytes,
                    session_id=session_id,
                    mime_type=raw_block.mime_type,
                    alt_text=alt,
                )
                blocks.append(
                    ContentBlock(
                        type=BlockType.IMAGE,
                        image_url=stored.url,
                        image_path=str(stored.local_path),
                        alt_text=alt,
                        section=current_section,
                        turn=turn,
                    )
                )

        logger.info(
            "Processed %d blocks (%d text/heading, %d images) for session turn %d",
            len(blocks),
            sum(1 for b in blocks if b.type != BlockType.IMAGE),
            sum(1 for b in blocks if b.type == BlockType.IMAGE),
            turn,
        )
        return blocks


# ---------------------------------------------------------------------------
# Text parsing helpers
# ---------------------------------------------------------------------------

# Matches markdown headings: ## HEADING or # HEADING
_HEADING_RE = re.compile(r"^#{1,3}\s+(.+)$", re.MULTILINE)

# Section names that indicate the summary card
_SUMMARY_SECTIONS = {"summary", "key takeaways", "recap", "tldr", "tl;dr"}


def _split_by_headings(text: str, turn: int) -> list[ContentBlock]:
    """
    Split a text block into ContentBlocks, detecting headings and section types.

    - Lines starting with ## → HEADING blocks
    - Remaining paragraphs → TEXT blocks
    - If the section name matches a summary keyword → SUMMARY blocks
    """
    blocks: list[ContentBlock] = []
    # Split on heading boundaries
    parts = re.split(r"(^#{1,3}\s+.+$)", text, flags=re.MULTILINE)

    current_section: str | None = None
    is_summary = False

    for part in parts:
        part = part.strip()
        if not part:
            continue

        heading_match = re.match(r"^#{1,3}\s+(.+)$", part)
        if heading_match:
            heading_text = heading_match.group(1).strip()
            current_section = heading_text
            is_summary = current_section.lower().strip("* ") in _SUMMARY_SECTIONS
            blocks.append(
                ContentBlock(
                    type=BlockType.HEADING,
                    text=heading_text,
                    section=current_section,
                    turn=turn,
                )
            )
        else:
            # Regular text — split into paragraphs
            paragraphs = [p.strip() for p in part.split("\n\n") if p.strip()]
            for para in paragraphs:
                btype = BlockType.SUMMARY if is_summary else BlockType.TEXT
                blocks.append(
                    ContentBlock(
                        type=btype,
                        text=para,
                        section=current_section,
                        turn=turn,
                    )
                )

    return blocks
