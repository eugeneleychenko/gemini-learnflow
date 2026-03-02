"""
Pydantic models for LearnFlow explainer sessions.

Covers:
  - ExplainerSession   — full session state (topic + all content blocks)
  - ContentBlock       — a single piece of generated content (text or image)
  - FollowUpEntry      — a recorded follow-up Q&A
  - API request/response shapes
"""
from __future__ import annotations

from enum import Enum
from typing import Optional
from uuid import uuid4

from pydantic import BaseModel, Field


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------

class BlockType(str, Enum):
    """Type of a content block in the explainer output."""
    TEXT = "text"
    IMAGE = "image"
    HEADING = "heading"
    SUMMARY = "summary"


class ExplainerStatus(str, Enum):
    """Current generation status of the session."""
    PENDING = "pending"
    GENERATING = "generating"
    READY = "ready"
    ERROR = "error"


# ---------------------------------------------------------------------------
# Content building blocks
# ---------------------------------------------------------------------------

class ContentBlock(BaseModel):
    """
    A single block of generated explainer content.

    TEXT / HEADING / SUMMARY blocks carry `text`.
    IMAGE blocks carry `image_url` and `alt_text`.
    """
    id: str = Field(default_factory=lambda: str(uuid4())[:8])
    type: BlockType
    # TEXT / HEADING / SUMMARY
    text: Optional[str] = None
    # IMAGE
    image_url: Optional[str] = None
    image_path: Optional[str] = None
    alt_text: Optional[str] = None
    # Ordering / metadata
    section: Optional[str] = None    # e.g. "Introduction", "How it Works", "Summary"
    turn: int = 0                    # Which generation turn produced this block


# ---------------------------------------------------------------------------
# Follow-up context
# ---------------------------------------------------------------------------

class FollowUpEntry(BaseModel):
    """One recorded follow-up question + the blocks generated in response."""
    id: str = Field(default_factory=lambda: str(uuid4())[:8])
    question: str
    blocks: list[ContentBlock] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Session state
# ---------------------------------------------------------------------------

class ExplainerSession(BaseModel):
    """Full state of an active LearnFlow explanation session."""
    session_id: str = Field(default_factory=lambda: str(uuid4()))
    topic: str
    status: ExplainerStatus = ExplainerStatus.PENDING
    blocks: list[ContentBlock] = Field(default_factory=list)
    follow_ups: list[FollowUpEntry] = Field(default_factory=list)
    # Conversation history for multi-turn coherence (text only — images in blocks)
    history: list[dict] = Field(default_factory=list)
    turn: int = 0
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# API request / response shapes
# ---------------------------------------------------------------------------

class StartExplainerRequest(BaseModel):
    """Body for POST /explain/start"""
    topic: str = Field(
        ...,
        min_length=3,
        max_length=500,
        description="The topic or question to explain visually",
        examples=[
            "How mRNA vaccines work",
            "Quantum computing basics",
            "The 2008 financial crisis",
            "How neural networks learn",
            "The water cycle explained",
        ],
    )


class FollowUpRequest(BaseModel):
    """Body for POST /explain/{id}/followup"""
    question: str = Field(
        ...,
        min_length=3,
        max_length=1000,
        description="Follow-up question to deepen the explanation",
    )


class ExplainerResponse(BaseModel):
    """Unified response returned to the frontend after each generation."""
    session_id: str
    topic: str
    status: ExplainerStatus
    blocks: list[ContentBlock]          # New blocks generated this turn
    follow_up_id: Optional[str] = None  # Set when this is a follow-up response
    turn: int
    error: Optional[str] = None


class ExplainerSessionDetail(BaseModel):
    """Full session detail — all blocks + follow-ups (GET /explain/{id})."""
    session_id: str
    topic: str
    status: ExplainerStatus
    all_blocks: list[ContentBlock]
    follow_ups: list[FollowUpEntry]
    turn: int
