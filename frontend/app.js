/**
 * LearnFlow — Frontend App
 *
 * Architecture:
 *   - Vanilla JS, no build step required
 *   - State machine: HOME → GENERATING → READING → FOLLOWING_UP
 *   - Blocks arrive from the API and are rendered progressively with
 *     IntersectionObserver-based scroll-reveal animations
 *   - Follow-up answers are appended inline after existing content
 */

// ── API config ─────────────────────────────────────────────────────────────
const API_BASE = window.location.origin;

// ── State ──────────────────────────────────────────────────────────────────
let state = {
  sessionId: null,
  topic: null,
  phase: 'HOME',  // HOME | GENERATING | READING | FOLLOWING_UP
  followUpCount: 0,
};

// ── DOM refs ───────────────────────────────────────────────────────────────
const homeScreen      = document.getElementById('home-screen');
const explainerView   = document.getElementById('explainer-view');
const topicForm       = document.getElementById('topic-form');
const topicInput      = document.getElementById('topic-input');
const explainBtn      = document.getElementById('explain-btn');
const contentStream   = document.getElementById('content-stream');
const articleTitle    = document.getElementById('article-title');
const readTime        = document.getElementById('read-time');
const progressBar     = document.getElementById('progress-bar');
const progressFill    = document.getElementById('progress-fill');
const backBtn         = document.getElementById('back-btn');
const exportBtn       = document.getElementById('export-btn');
const followupPanel   = document.getElementById('followup-panel');
const followupForm    = document.getElementById('followup-form');
const followupInput   = document.getElementById('followup-input');
const followupBtn     = document.getElementById('followup-btn');
const followupHistory = document.getElementById('followup-history');

// ── IntersectionObserver for scroll-reveal ─────────────────────────────────
const revealObserver = new IntersectionObserver(
  (entries) => {
    entries.forEach((entry) => {
      if (entry.isIntersecting) {
        entry.target.classList.add('visible');
        revealObserver.unobserve(entry.target);
      }
    });
  },
  { threshold: 0.1, rootMargin: '0px 0px -40px 0px' }
);

function observeBlock(el) {
  revealObserver.observe(el);
}

// ── Navigation helpers ─────────────────────────────────────────────────────

function showHome() {
  state = { sessionId: null, topic: null, phase: 'HOME', followUpCount: 0 };
  homeScreen.hidden = false;
  explainerView.hidden = true;
  progressBar.hidden = true;
  contentStream.innerHTML = '';
  followupHistory.innerHTML = '';
  exportBtn.hidden = true;
  followupPanel.hidden = true;
  topicInput.value = '';
  setProgress(0);
  window.scrollTo({ top: 0, behavior: 'smooth' });
}

function showExplainer(topic) {
  state.topic = topic;
  state.phase = 'GENERATING';
  homeScreen.hidden = true;
  explainerView.hidden = false;
  articleTitle.textContent = topic;
  readTime.textContent = 'Generating…';
  contentStream.innerHTML = '';
  followupPanel.hidden = true;
  exportBtn.hidden = true;
  progressBar.hidden = false;
  setProgress(5);
  window.scrollTo({ top: 0, behavior: 'instant' });
}

function setProgress(pct) {
  progressFill.style.width = `${pct}%`;
  if (pct >= 100) {
    setTimeout(() => { progressBar.hidden = true; setProgress(0); }, 600);
  }
}

// ── Block rendering ────────────────────────────────────────────────────────

/**
 * Render an API ContentBlock into a DOM element.
 * Returns the element (not yet appended to DOM).
 */
function renderBlock(block, container = contentStream) {
  const wrap = document.createElement('div');
  wrap.className = 'block';
  wrap.dataset.blockId = block.id;

  switch (block.type) {
    case 'heading':
      wrap.classList.add('block-heading');
      wrap.textContent = block.text || '';
      break;

    case 'text': {
      wrap.classList.add('block-text');
      wrap.innerHTML = mdToHtml(block.text || '');
      break;
    }

    case 'summary': {
      wrap.classList.add('block-summary');
      wrap.innerHTML = mdToHtml(block.text || '');
      break;
    }

    case 'image': {
      wrap.classList.add('block-image');
      const fig = document.createElement('figure');
      const img = document.createElement('img');
      img.src = block.image_url;
      img.alt = block.alt_text || 'Diagram';
      img.loading = 'lazy';

      // Show shimmer placeholder until image loads
      const shimmer = document.createElement('div');
      shimmer.className = 'image-placeholder';
      fig.appendChild(shimmer);

      img.onload = () => {
        shimmer.replaceWith(img);
        const caption = document.createElement('figcaption');
        caption.textContent = block.alt_text || 'Visual diagram';
        fig.appendChild(caption);
      };
      img.onerror = () => {
        shimmer.style.background = '#fee2e2';
        shimmer.style.height = '80px';
        shimmer.textContent = '⚠ Image unavailable';
        shimmer.style.display = 'flex';
        shimmer.style.alignItems = 'center';
        shimmer.style.justifyContent = 'center';
        shimmer.style.fontSize = '14px';
        shimmer.style.color = '#991b1b';
      };

      wrap.appendChild(fig);
      break;
    }

    default:
      return null;
  }

  container.appendChild(wrap);
  // Stagger animations a bit for smoother feel
  setTimeout(() => observeBlock(wrap), 50);
  return wrap;
}

function appendGeneratingPulse() {
  const el = document.createElement('div');
  el.className = 'generating-pulse';
  el.id = 'generating-pulse';
  el.innerHTML = '<span class="pulse-dot"></span> Gemini is generating your visual explainer…';
  contentStream.appendChild(el);
  return el;
}

function removeGeneratingPulse() {
  const el = document.getElementById('generating-pulse');
  if (el) el.remove();
}

// ── Markdown → HTML (minimal inline) ──────────────────────────────────────

function mdToHtml(text) {
  // Escape HTML
  let html = text
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');

  // Bold **text**
  html = html.replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>');
  // Italic *text*
  html = html.replace(/(?<!\*)\*(?!\*)(.+?)(?<!\*)\*(?!\*)/g, '<em>$1</em>');
  // Code `text`
  html = html.replace(/`([^`]+)`/g, '<code>$1</code>');

  // Bullet lists
  const lines = html.split('\n');
  const out = [];
  let inList = false;
  for (const line of lines) {
    const stripped = line.trim();
    if (stripped.startsWith('- ') || stripped.startsWith('• ')) {
      if (!inList) { out.push('<ul>'); inList = true; }
      out.push(`<li>${stripped.slice(2)}</li>`);
    } else {
      if (inList) { out.push('</ul>'); inList = false; }
      if (stripped) out.push(stripped);
    }
  }
  if (inList) out.push('</ul>');
  return out.join(' ');
}

// ── Estimate read time ─────────────────────────────────────────────────────

function estimateReadTime(blocks) {
  const wordCount = blocks
    .filter(b => b.text)
    .reduce((n, b) => n + (b.text || '').split(/\s+/).length, 0);
  const mins = Math.max(1, Math.round(wordCount / 200));
  return `${mins} min read`;
}

// ── API calls ──────────────────────────────────────────────────────────────

async function startExplanation(topic) {
  const resp = await fetch(`${API_BASE}/explain/start`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ topic }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || 'Failed to start explanation');
  }
  return resp.json();
}

async function sendFollowUp(sessionId, question) {
  const resp = await fetch(`${API_BASE}/explain/${sessionId}/followup`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question }),
  });
  if (!resp.ok) {
    const err = await resp.json().catch(() => ({ detail: resp.statusText }));
    throw new Error(err.detail || 'Failed to get answer');
  }
  return resp.json();
}

// ── Main flow ──────────────────────────────────────────────────────────────

async function runExplainer(topic) {
  showExplainer(topic);
  const pulse = appendGeneratingPulse();
  setProgress(15);

  // Set button to loading state
  const btnText = explainBtn.querySelector('.btn-text');
  const btnLoader = explainBtn.querySelector('.btn-loader');
  btnText.hidden = true;
  btnLoader.hidden = false;
  explainBtn.disabled = true;

  try {
    // Animate progress while waiting
    let prog = 15;
    const progInterval = setInterval(() => {
      prog = Math.min(prog + 3, 80);
      setProgress(prog);
    }, 800);

    const data = await startExplanation(topic);

    clearInterval(progInterval);
    setProgress(90);
    removeGeneratingPulse();

    if (data.error) {
      toast(`Error: ${data.error}`, 'error');
      showHome();
      return;
    }

    state.sessionId = data.session_id;
    state.phase = 'READING';

    // Render all blocks
    for (const block of data.blocks) {
      renderBlock(block);
    }

    // Update read time
    readTime.textContent = estimateReadTime(data.blocks);
    setProgress(100);

    // Show export + follow-up panel
    exportBtn.hidden = false;
    followupPanel.hidden = false;

    // Scroll to first content block
    setTimeout(() => {
      const first = contentStream.querySelector('.block');
      if (first) first.scrollIntoView({ behavior: 'smooth', block: 'start' });
    }, 400);

  } catch (err) {
    removeGeneratingPulse();
    toast(err.message || 'Something went wrong', 'error');
    showHome();
  } finally {
    btnText.hidden = false;
    btnLoader.hidden = true;
    explainBtn.disabled = false;
  }
}

async function runFollowUp(question) {
  if (!state.sessionId) return;
  state.followUpCount++;
  state.phase = 'FOLLOWING_UP';

  // Lock UI
  followupBtn.disabled = true;
  followupInput.disabled = true;
  const fuBtnText = followupBtn.querySelector('.btn-text');
  const fuBtnLoader = followupBtn.querySelector('.btn-loader');
  fuBtnText.hidden = true;
  fuBtnLoader.hidden = false;

  // Scroll to bottom of current content to show new content arriving
  window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' });

  // Create follow-up section container
  const section = document.createElement('div');
  section.className = 'followup-section block';

  const qEl = document.createElement('div');
  qEl.className = 'followup-question';
  qEl.textContent = question;
  section.appendChild(qEl);

  const pulse = document.createElement('div');
  pulse.className = 'generating-pulse';
  pulse.innerHTML = '<span class="pulse-dot"></span> Generating answer with diagrams…';
  section.appendChild(pulse);

  contentStream.appendChild(section);
  setTimeout(() => observeBlock(section), 50);
  section.scrollIntoView({ behavior: 'smooth', block: 'start' });

  try {
    const data = await sendFollowUp(state.sessionId, question);

    // Remove pulse
    pulse.remove();

    if (data.error) {
      const errEl = document.createElement('p');
      errEl.style.color = 'var(--danger)';
      errEl.textContent = `Error: ${data.error}`;
      section.appendChild(errEl);
    } else {
      // Render follow-up blocks inside the section
      for (const block of data.blocks) {
        renderBlock(block, section);
      }
    }

    // Add chip to followup history
    const chip = document.createElement('span');
    chip.className = 'fu-chip';
    chip.textContent = question.length > 40 ? question.slice(0, 40) + '…' : question;
    followupHistory.appendChild(chip);

    followupInput.value = '';
    state.phase = 'READING';

  } catch (err) {
    pulse.remove();
    const errEl = document.createElement('p');
    errEl.style.color = 'var(--danger)';
    errEl.style.fontSize = '14px';
    errEl.textContent = err.message;
    section.appendChild(errEl);
    state.phase = 'READING';
  } finally {
    followupBtn.disabled = false;
    followupInput.disabled = false;
    fuBtnText.hidden = false;
    fuBtnLoader.hidden = true;
    followupInput.focus();
  }
}

// ── Export ─────────────────────────────────────────────────────────────────

async function exportSession() {
  if (!state.sessionId) return;
  const url = `${API_BASE}/explain/${state.sessionId}/export/html`;
  const a = document.createElement('a');
  a.href = url;
  a.download = `learnflow-${state.sessionId}.html`;
  a.click();
  toast('HTML export downloaded!', 'success');
}

// ── Toast ──────────────────────────────────────────────────────────────────

function toast(message, type = 'info') {
  const container = document.getElementById('toast-container');
  const el = document.createElement('div');
  el.className = `toast ${type}`;
  el.textContent = message;
  container.appendChild(el);
  setTimeout(() => el.remove(), 4000);
}

// ── Event listeners ────────────────────────────────────────────────────────

topicForm.addEventListener('submit', (e) => {
  e.preventDefault();
  const topic = topicInput.value.trim();
  if (!topic) return;
  runExplainer(topic);
});

backBtn.addEventListener('click', showHome);

exportBtn.addEventListener('click', exportSession);

followupForm.addEventListener('submit', (e) => {
  e.preventDefault();
  const q = followupInput.value.trim();
  if (!q || state.phase === 'FOLLOWING_UP') return;
  runFollowUp(q);
});

// Suggestion chips
document.getElementById('suggestion-chips').addEventListener('click', (e) => {
  const chip = e.target.closest('.chip');
  if (!chip) return;
  const topic = chip.dataset.topic;
  topicInput.value = topic;
  runExplainer(topic);
});

// ── Init ───────────────────────────────────────────────────────────────────
showHome();
