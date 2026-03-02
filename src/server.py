"""
LearnFlow FastAPI backend.

Endpoints:
  POST /explain/start              → begin a new explanation session
  POST /explain/{id}/followup      → ask a follow-up question
  GET  /explain/{id}               → fetch full session state
  GET  /explain/{id}/export/html   → export explanation as standalone HTML
  GET  /health                     → health check

Images are served from IMAGE_DIR via StaticFiles at /images/*.
Frontend is served at root from /frontend/index.html.

Sessions are stored in-memory (dict) for the demo.
For production, swap _sessions with Firestore client calls.
"""
from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from .explainer_engine import ExplainerEngine
from .image_storage import get_image_dir
from .models import (
    ExplainerResponse,
    ExplainerSession,
    ExplainerSessionDetail,
    ExplainerStatus,
    FollowUpRequest,
    StartExplainerRequest,
)

# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# In-memory session store  (swap with Firestore for production)
# ---------------------------------------------------------------------------
_sessions: dict[str, ExplainerSession] = {}


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------

@asynccontextmanager
async def lifespan(app: FastAPI):
    """Startup / shutdown lifecycle."""
    logger.info("LearnFlow starting up…")
    img_dir = get_image_dir()
    logger.info("Image directory: %s", img_dir)
    yield
    logger.info("LearnFlow shutting down.")


app = FastAPI(
    title="LearnFlow",
    description="Visual Educational Explainer powered by Gemini interleaved text + image output",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

# Serve generated images at /images/<session_id>/<filename>
_img_dir = get_image_dir()
app.mount("/images", StaticFiles(directory=str(_img_dir), html=False), name="images")

# Serve frontend static files
_frontend_dir = Path(__file__).parent.parent / "frontend"
if _frontend_dir.exists():
    app.mount("/static", StaticFiles(directory=str(_frontend_dir), html=False), name="static")

# ---------------------------------------------------------------------------
# Shared engine instance
# ---------------------------------------------------------------------------

_engine = ExplainerEngine()


def _get_session(session_id: str) -> ExplainerSession:
    session = _sessions.get(session_id)
    if not session:
        raise HTTPException(status_code=404, detail=f"Session '{session_id}' not found")
    return session


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
async def index():
    """Serve the frontend index.html."""
    index_path = _frontend_dir / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"message": "LearnFlow API — frontend not found. See /docs for API."}


@app.get("/health")
async def health() -> dict[str, Any]:
    return {
        "status": "ok",
        "service": "learnflow",
        "active_sessions": len(_sessions),
    }


@app.post("/explain/start", response_model=ExplainerResponse)
async def start_explanation(request: StartExplainerRequest) -> ExplainerResponse:
    """
    Start a new visual explanation for the given topic.

    Body:
      - topic: The subject to explain (required)

    Returns the first batch of ContentBlocks (text + images) as they stream
    from Gemini. This is a single-shot call — no streaming in v1.
    """
    session = ExplainerSession(topic=request.topic)
    _sessions[session.session_id] = session

    logger.info(
        "Starting explanation session %s: %s",
        session.session_id, request.topic[:80]
    )

    try:
        response = await _engine.explain(session)
    except Exception as exc:
        logger.error("Error starting explanation: %s", exc, exc_info=True)
        del _sessions[session.session_id]
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return response


@app.post("/explain/{session_id}/followup", response_model=ExplainerResponse)
async def follow_up(session_id: str, request: FollowUpRequest) -> ExplainerResponse:
    """
    Ask a follow-up question about the current topic.

    Body:
      - question: The follow-up question (required)

    Returns new ContentBlocks addressing the question, interleaved with
    additional diagrams.
    """
    session = _get_session(session_id)

    if session.status == ExplainerStatus.GENERATING:
        raise HTTPException(status_code=409, detail="Session is still generating")

    logger.info(
        "Follow-up for session %s: %s",
        session_id, request.question[:80]
    )

    try:
        response, _entry = await _engine.follow_up(session, request.question)
    except Exception as exc:
        logger.error("Error processing follow-up: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return response


@app.get("/explain/{session_id}", response_model=ExplainerSessionDetail)
async def get_session(session_id: str) -> ExplainerSessionDetail:
    """Return the full session state — all blocks and follow-ups."""
    session = _get_session(session_id)
    return ExplainerSessionDetail(
        session_id=session.session_id,
        topic=session.topic,
        status=session.status,
        all_blocks=session.blocks,
        follow_ups=session.follow_ups,
        turn=session.turn,
    )


@app.get("/explain/{session_id}/export/html", response_class=HTMLResponse)
async def export_html(session_id: str) -> HTMLResponse:
    """
    Export the explanation as a standalone, shareable HTML page.

    The exported page is self-contained — images are linked by URL so the
    recipient needs no backend (just image hosting, e.g. GCS public URLs).
    """
    session = _get_session(session_id)

    if not session.blocks:
        raise HTTPException(status_code=400, detail="No content to export yet")

    html = _render_export_html(session)
    return HTMLResponse(
        content=html,
        headers={
            "Content-Disposition": f'attachment; filename="learnflow-{session_id}.html"'
        },
    )


# ---------------------------------------------------------------------------
# HTML export renderer
# ---------------------------------------------------------------------------

def _render_export_html(session: ExplainerSession) -> str:
    """Render a full standalone HTML page for the exported explanation."""
    from .models import BlockType

    blocks_html = ""
    for block in session.blocks:
        if block.type == BlockType.HEADING:
            blocks_html += f'<h2 class="section-heading">{_esc(block.text or "")}</h2>\n'
        elif block.type == BlockType.TEXT:
            blocks_html += f'<p class="prose">{_md_inline(block.text or "")}</p>\n'
        elif block.type == BlockType.SUMMARY:
            blocks_html += f'<p class="summary-text">{_md_inline(block.text or "")}</p>\n'
        elif block.type == BlockType.IMAGE:
            url = block.image_url or ""
            alt = _esc(block.alt_text or "Diagram")
            blocks_html += (
                f'<figure class="diagram">'
                f'<img src="{url}" alt="{alt}" loading="lazy" />'
                f'<figcaption>{alt}</figcaption>'
                f'</figure>\n'
            )

    # Follow-up sections
    followups_html = ""
    for fu in session.follow_ups:
        q_esc = _esc(fu.question)
        followups_html += f'<div class="followup-section"><h3 class="followup-q">Q: {q_esc}</h3>\n'
        for block in fu.blocks:
            if block.type == BlockType.HEADING:
                followups_html += f'<h4>{_esc(block.text or "")}</h4>\n'
            elif block.type in (BlockType.TEXT, BlockType.SUMMARY):
                followups_html += f'<p>{_md_inline(block.text or "")}</p>\n'
            elif block.type == BlockType.IMAGE:
                url = block.image_url or ""
                alt = _esc(block.alt_text or "Diagram")
                followups_html += (
                    f'<figure class="diagram">'
                    f'<img src="{url}" alt="{alt}" loading="lazy" />'
                    f'<figcaption>{alt}</figcaption>'
                    f'</figure>\n'
                )
        followups_html += '</div>\n'

    topic_esc = _esc(session.topic)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>LearnFlow: {topic_esc}</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{
    font-family: 'Georgia', 'Times New Roman', serif;
    background: #f8f9fa;
    color: #1a1a2e;
    line-height: 1.8;
  }}
  .header {{
    background: linear-gradient(135deg, #667eea, #764ba2);
    color: white;
    padding: 48px 32px;
    text-align: center;
  }}
  .brand {{ font-size: 14px; letter-spacing: 4px; text-transform: uppercase; opacity: 0.8; margin-bottom: 12px; }}
  .title {{ font-size: clamp(28px, 5vw, 48px); font-weight: 700; font-family: sans-serif; }}
  .content {{ max-width: 800px; margin: 0 auto; padding: 48px 24px; }}
  .section-heading {{
    font-family: sans-serif; font-size: 24px; font-weight: 700;
    color: #667eea; margin: 48px 0 16px; border-bottom: 2px solid #e0e7ff;
    padding-bottom: 8px;
  }}
  .prose {{ margin-bottom: 20px; font-size: 17px; color: #2d3748; }}
  .summary-text {{
    background: linear-gradient(135deg, #f0f4ff, #e8f0ff);
    border-left: 4px solid #667eea;
    padding: 12px 20px; border-radius: 0 8px 8px 0;
    margin-bottom: 12px; font-size: 16px;
  }}
  .diagram {{
    margin: 32px 0; text-align: center;
    background: white; border-radius: 12px;
    padding: 20px; box-shadow: 0 4px 20px rgba(0,0,0,0.08);
  }}
  .diagram img {{ max-width: 100%; border-radius: 8px; }}
  .diagram figcaption {{ margin-top: 12px; font-size: 13px; color: #718096; font-family: sans-serif; }}
  .followup-section {{
    background: white; border-radius: 12px; padding: 32px;
    margin: 32px 0; box-shadow: 0 4px 20px rgba(0,0,0,0.06);
    border-top: 4px solid #48bb78;
  }}
  .followup-q {{ font-family: sans-serif; font-size: 18px; color: #276749; margin-bottom: 20px; }}
  .footer {{
    text-align: center; padding: 32px; color: #a0aec0;
    font-family: sans-serif; font-size: 13px;
    border-top: 1px solid #e2e8f0; margin-top: 48px;
  }}
  strong {{ color: #4a5568; font-weight: 700; }}
  em {{ font-style: italic; color: #4a5568; }}
  code {{ background: #edf2f7; padding: 2px 6px; border-radius: 4px; font-size: 14px; }}
</style>
</head>
<body>
<div class="header">
  <div class="brand">LearnFlow · Visual Explainer</div>
  <h1 class="title">{topic_esc}</h1>
</div>
<div class="content">
{blocks_html}
{followups_html}
</div>
<div class="footer">
  Generated by LearnFlow · Powered by Gemini · Session {_esc(session.session_id)}
</div>
</body>
</html>"""


def _esc(text: str) -> str:
    """Basic HTML escaping."""
    return (
        text
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace('"', "&quot;")
    )


def _md_inline(text: str) -> str:
    """Convert basic markdown inline formatting to HTML, then escape."""
    import re
    # Escape HTML first
    text = _esc(text)
    # Bold **text**
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    # Italic *text*
    text = re.sub(r"\*(.+?)\*", r"<em>\1</em>", text)
    # Inline code `text`
    text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
    # Bullet points (lines starting with - or *)
    lines = text.split("\n")
    out = []
    in_list = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("- ") or stripped.startswith("• "):
            if not in_list:
                out.append("<ul>")
                in_list = True
            out.append(f"<li>{stripped[2:]}</li>")
        else:
            if in_list:
                out.append("</ul>")
                in_list = False
            if stripped:
                out.append(stripped)
    if in_list:
        out.append("</ul>")
    return " ".join(out)
