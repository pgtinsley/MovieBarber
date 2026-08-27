const $ = (selector) => document.querySelector(selector);
const state = { selected: null, sourceJobId: null, analysis: null };

function showToast(message, isError = false) {
  const toast = $("#toast");
  toast.textContent = message;
  toast.className = `toast${isError ? " error" : ""}`;
  clearTimeout(showToast.timer);
  showToast.timer = setTimeout(() => toast.classList.add("hidden"), 5000);
}

async function api(url, options = {}) {
  const response = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `Request failed (${response.status})`);
  return data;
}

function reveal(element) {
  element.classList.remove("hidden");
  setTimeout(() => element.scrollIntoView({ behavior: "smooth", block: "start" }), 50);
}

function setBusy(button, busy, label) {
  button.disabled = busy;
  const span = button.querySelector("span");
  if (busy) {
    button.dataset.label = span.textContent;
    span.textContent = label;
  } else if (button.dataset.label) {
    span.textContent = button.dataset.label;
  }
}

async function checkHealth() {
  const indicator = $("#systemStatus");
  try {
    const health = await api("/api/health");
    if (health.ready) {
      indicator.className = "system-status ready";
      indicator.innerHTML = `<span></span> Studio ready · ${health.model}`;
    } else {
      const missing = Object.entries({ ffmpeg: health.ffmpeg, "yt-dlp": health.yt_dlp, whisper: health.whisper, pillow: health.pillow })
        .filter(([, ok]) => !ok).map(([name]) => name).join(", ");
      indicator.className = "system-status error";
      indicator.innerHTML = `<span></span> Missing ${missing}`;
      showToast(`Setup needed: missing ${missing}. See README.md.`, true);
    }
  } catch (_) {
    indicator.className = "system-status error";
    indicator.innerHTML = "<span></span> Studio unavailable";
  }
}

$("#searchForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.currentTarget.querySelector("button[type=submit]");
  const query = $("#sceneQuery").value.trim();
  setBusy(button, true, "Searching…");
  try {
    const { results } = await api("/api/search", { method: "POST", body: JSON.stringify({ query }) });
    renderResults(results);
    $("#resultSummary").textContent = `${results.length} possible sources found. Select the closest scene.`;
    reveal($("#resultsSection"));
  } catch (error) {
    showToast(error.message, true);
  } finally {
    setBusy(button, false);
  }
});

function renderResults(results) {
  const grid = $("#resultsGrid");
  grid.replaceChildren();
  results.forEach((result) => {
    const card = document.createElement("button");
    card.type = "button";
    card.className = "result-card";
    card.innerHTML = `
      <div class="thumb"><img loading="lazy" alt="" src="${escapeAttribute(result.thumbnail)}"><span class="duration">${escapeHtml(result.duration_text || "VIDEO")}</span></div>
      <div class="card-copy"><h3>${escapeHtml(result.title)}</h3><p>${escapeHtml(result.channel)}</p></div>`;
    card.addEventListener("click", () => selectResult(result, card));
    grid.appendChild(card);
  });
}

function selectResult(result, card) {
  document.querySelectorAll(".result-card").forEach((item) => item.classList.remove("selected"));
  card.classList.add("selected");
  state.selected = result;
  $("#selectedSource").innerHTML = `<img alt="" src="${escapeAttribute(result.thumbnail)}"><div><h3>${escapeHtml(result.title)}</h3><p>${escapeHtml(result.channel)} · ${escapeHtml(result.duration_text || "duration unknown")}</p></div>`;
  const query = $("#sceneQuery").value.trim();
  const quoted = query.match(/[“\"]([^”\"]+)[”\"]/);
  $("#quoteInput").value = quoted ? quoted[1] : query;
  reveal($("#quoteSection"));
  $("#quoteInput").focus();
}

$("#analyzeForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  if (!state.selected) return showToast("Choose a YouTube result first.", true);
  const button = event.currentTarget.querySelector("button[type=submit]");
  setBusy(button, true, "Starting…");
  try {
    const response = await api("/api/analyze", {
      method: "POST",
      body: JSON.stringify({ video_url: state.selected.url, quote: $("#quoteInput").value.trim() }),
    });
    reveal($("#progressSection"));
    state.sourceJobId = response.job_id;
    const result = await pollJob(response.job_id);
    state.analysis = result;
    setupEditor(result);
  } catch (error) {
    showToast(error.message, true);
    $("#progressSection").classList.add("hidden");
  } finally {
    setBusy(button, false);
  }
});

async function pollJob(jobId) {
  while (true) {
    const job = await api(`/api/jobs/${jobId}`);
    $("#progressStage").textContent = job.stage;
    $("#progressBar").style.width = `${job.progress}%`;
    $("#progressValue").textContent = `${job.progress}%`;
    if (job.status === "complete") return job.result;
    if (job.status === "error") throw new Error(job.error || "Processing failed.");
    await new Promise((resolve) => setTimeout(resolve, 1200));
  }
}

function setupEditor(result) {
  $("#progressSection").classList.add("hidden");
  const video = $("#sourceVideo");
  video.src = result.source_url;
  $("#durationReadout").textContent = formatTime(result.duration);
  const list = $("#matchesList");
  list.replaceChildren();
  result.matches.forEach((match, index) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `match-button${index === 0 ? " selected" : ""}`;
    button.innerHTML = `<b>${match.confidence}%</b><span>${escapeHtml(match.text)}</span>`;
    button.addEventListener("click", () => useMatch(match, button));
    list.appendChild(button);
  });
  useMatch(result.matches[0], list.firstElementChild);
  $("#overlayInput").value = $("#quoteInput").value.trim();
  reveal($("#editorSection"));
}

function useMatch(match, button) {
  document.querySelectorAll(".match-button").forEach((item) => item.classList.remove("selected"));
  button?.classList.add("selected");
  $("#startInput").value = match.suggested_start.toFixed(3);
  $("#endInput").value = match.suggested_end.toFixed(3);
  const video = $("#sourceVideo");
  video.currentTime = match.suggested_start;
  video.play().catch(() => {});
}

$("#sourceVideo").addEventListener("timeupdate", (event) => {
  $("#currentTime").textContent = formatTime(event.currentTarget.currentTime);
});

$("#exportButton").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  setBusy(button, true, "Rendering…");
  try {
    const { job_id: jobId } = await api("/api/export", {
      method: "POST",
      body: JSON.stringify({
        source_job_id: state.sourceJobId,
        start: Number($("#startInput").value),
        end: Number($("#endInput").value),
        overlay_text: $("#overlayInput").value,
        position: $("#positionInput").value,
      }),
    });
    reveal($("#progressSection"));
    const result = await pollJob(jobId);
    $("#progressSection").classList.add("hidden");
    $("#finishedVideo").src = result.preview_url;
    $("#downloadButton").href = result.download_url;
    reveal($("#finishedSection"));
  } catch (error) {
    showToast(error.message, true);
    $("#progressSection").classList.add("hidden");
  } finally {
    setBusy(button, false);
  }
});

function setupSpeechRecognition() {
  const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  const button = $("#micButton");
  if (!SpeechRecognition) {
    button.disabled = true;
    button.title = "Voice input is not supported in this browser";
    return;
  }
  const recognition = new SpeechRecognition();
  recognition.lang = "en-US";
  recognition.interimResults = true;
  recognition.continuous = false;
  let original = "";
  button.addEventListener("click", () => {
    if (button.classList.contains("listening")) return recognition.stop();
    original = $("#sceneQuery").value.trim();
    recognition.start();
  });
  recognition.onstart = () => {
    button.classList.add("listening");
    $("#voiceHint").textContent = "Listening… click the microphone to stop";
  };
  recognition.onresult = (event) => {
    const spoken = Array.from(event.results).map((result) => result[0].transcript).join(" ");
    $("#sceneQuery").value = `${original}${original ? " " : ""}${spoken}`;
  };
  recognition.onerror = (event) => showToast(`Microphone: ${event.error}`, true);
  recognition.onend = () => {
    button.classList.remove("listening");
    $("#voiceHint").textContent = "Type a description or use your microphone";
  };
}

function formatTime(value) {
  const seconds = Math.max(0, Number(value) || 0);
  const mins = Math.floor(seconds / 60);
  const secs = Math.floor(seconds % 60);
  const millis = Math.floor((seconds % 1) * 1000);
  return `${String(mins).padStart(2, "0")}:${String(secs).padStart(2, "0")}.${String(millis).padStart(3, "0")}`;
}

function escapeHtml(value) {
  const element = document.createElement("div");
  element.textContent = value == null ? "" : String(value);
  return element.innerHTML;
}

function escapeAttribute(value) {
  return escapeHtml(value).replaceAll('"', "&quot;");
}

checkHealth();
setupSpeechRecognition();
