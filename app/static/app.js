(() => {
  // Sections
  const browserSection = document.getElementById("browser-section");
  const progressSection = document.getElementById("progress-section");
  const resultsSection = document.getElementById("results-section");

  // Subsonic connection controls
  const connectForm = document.getElementById("connect-form");
  const subsonicUrlInput = document.getElementById("subsonic-url");
  const subsonicUserInput = document.getElementById("subsonic-user");
  const subsonicPassInput = document.getElementById("subsonic-pass");
  const connectBtn = document.getElementById("connect-btn");
  const syncBtn = document.getElementById("sync-btn");
  const statusBadge = document.getElementById("status-badge");
  const cacheStatus = document.getElementById("cache-status");
  const connectError = document.getElementById("connect-error");

  // Selection controls
  const slotA = document.getElementById("slot-a");
  const slotB = document.getElementById("slot-b");
  const selectedAInfo = document.getElementById("selected-a-info");
  const selectedBInfo = document.getElementById("selected-b-info");
  const labelAInput = document.getElementById("label-a");
  const labelBInput = document.getElementById("label-b");
  const clearABtn = document.getElementById("clear-a-btn");
  const clearBBtn = document.getElementById("clear-b-btn");
  const compareBtn = document.getElementById("compare-btn");
  const compareError = document.getElementById("compare-error");

  // Recent jobs picker
  const recentJobsCard = document.getElementById("recent-jobs-card");
  const recentJobsSelect = document.getElementById("recent-jobs-select");
  const openJobBtn = document.getElementById("open-job-btn");
  const deleteRecentBtn = document.getElementById("delete-recent-btn");
  const refreshJobsBtn = document.getElementById("refresh-jobs-btn");

  // Preview player
  const previewBar = document.getElementById("preview-bar");
  const previewTitle = document.getElementById("preview-title");
  const previewSub = document.getElementById("preview-sub");
  const previewAudio = document.getElementById("preview-audio");
  const previewCloseBtn = document.getElementById("preview-close-btn");

  // Search & matches
  const searchInput = document.getElementById("search-input");
  const searchCount = document.getElementById("search-count");
  const searchResults = document.getElementById("search-results");
  const matchesCount = document.getElementById("matches-count");
  const matchesSubtitle = document.getElementById("matches-subtitle");
  const matchesResults = document.getElementById("matches-results");

  // Progress
  const progressPct = document.getElementById("progress-pct");
  const progressBarFill = document.getElementById("progress-bar-fill");
  const progressStage = document.getElementById("progress-stage");
  const jobError = document.getElementById("job-error");
  const backFromProgressBtn = document.getElementById("back-from-progress-btn");

  // Results & Player
  const resultsHeading = document.getElementById("results-heading");
  const summaryGrid = document.getElementById("summary-grid");
  const sectionsCard = document.getElementById("sections-card");
  const sectionsTableBody = document.getElementById("sections-table-body");
  const highlightsList = document.getElementById("highlights-list");
  const abSnippetSelect = document.getElementById("ab-snippet-sec");
  const overlayBar = document.getElementById("overlay-bar");
  const overlayCaption = document.getElementById("overlay-caption");
  const overlayAudio = document.getElementById("overlay-audio");
  const overlayCloseBtn = document.getElementById("overlay-close-btn");
  const keyTableBody = document.getElementById("key-table-body");
  const keyColA = document.getElementById("key-col-a");
  const keyColB = document.getElementById("key-col-b");
  const repeatsCard = document.getElementById("repeats-card");
  const repeatsList = document.getElementById("repeats-list");

  const audioA = document.getElementById("audio-a");
  const audioB = document.getElementById("audio-b");
  const playPauseBtn = document.getElementById("play-pause-btn");
  const timeReadoutA = document.getElementById("time-a");
  const timeReadoutB = document.getElementById("time-b");
  const playerLabelA = document.getElementById("player-label-a");
  const playerLabelB = document.getElementById("player-label-b");
  const audioCaptionA = document.getElementById("audio-caption-a");
  const audioCaptionB = document.getElementById("audio-caption-b");
  const soloBtns = document.querySelectorAll(".solo-btn");

  const copyLlmBtn = document.getElementById("copy-llm-btn");
  const exportLlmBtn = document.getElementById("export-llm-btn");
  const newCompareBtn = document.getElementById("new-compare-btn");
  const deleteJobBtn = document.getElementById("delete-job-btn");

  // State
  let selectedA = null;
  let selectedB = null;
  let lastSearchTracks = [];
  let lastMatchTracks = [];
  let searchDebounce = null;
  let isConfigured = false;
  let cachedTracksCount = 0;
  let previewTrackId = null;

  let currentJobId = null;
  let pollTimer = null;
  let charts = [];
  let seqTimer = null;
  let seqState = null; // { index, phase: "a" | "b" }

  function formatTime(sec) {
    const s = Math.max(0, Math.round(Number(sec) || 0));
    const m = Math.floor(s / 60);
    const rem = s % 60;
    return `${m}:${String(rem).padStart(2, "0")}`;
  }

  function formatTimestamp(ts) {
    if (!ts) return "never";
    return new Date(ts * 1000).toLocaleString();
  }

  function formatDefaultLabel(track) {
    const parts = [];
    if (track.artist) parts.push(track.artist);
    parts.push(track.title);
    let label = parts.join(" – ");
    if (track.year) label += ` (${track.year})`;
    return label;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function showError(el, msg) {
    el.textContent = msg;
    el.classList.remove("hidden");
  }

  function hideError(el) {
    el.textContent = "";
    el.classList.add("hidden");
  }

  // --- Subsonic Status / Connect / Sync ---

  function applyStatus(status) {
    isConfigured = Boolean(status.configured);
    cachedTracksCount = Number(status.cached_tracks || 0);
    if (status.server_url) subsonicUrlInput.value = status.server_url;
    if (status.username) subsonicUserInput.value = status.username;

    syncBtn.disabled = !isConfigured;

    if (isConfigured) {
      statusBadge.textContent = "Connected";
      statusBadge.className = "badge badge-ok";
    } else {
      statusBadge.textContent = "Not Connected";
      statusBadge.className = "badge badge-muted";
    }

    if (cachedTracksCount > 0) {
      cacheStatus.textContent = `${cachedTracksCount.toLocaleString()} tracks cached • Last synced ${formatTimestamp(status.synced_at)}`;
    } else {
      cacheStatus.textContent = isConfigured
        ? "Connected. Click Refresh Cache to download your track list."
        : "Enter your Subsonic username and password to connect and cache your library.";
    }
    updateCompareButton();
  }

  async function loadStatus() {
    try {
      const res = await fetch("/api/subsonic/status");
      const data = await res.json();
      applyStatus(data);
      if (data.cached_tracks > 0) {
        await runSearch(searchInput.value);
      }
    } catch (err) {
      showError(connectError, "Could not load Subsonic status.");
    }
  }

  connectForm.addEventListener("submit", async (e) => {
    e.preventDefault();
    hideError(connectError);
    connectBtn.disabled = true;
    connectBtn.textContent = "Connecting...";

    try {
      const connRes = await fetch("/api/subsonic/connect", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          url: subsonicUrlInput.value.trim(),
          username: subsonicUserInput.value.trim(),
          password: subsonicPassInput.value,
        }),
      });
      const connData = await connRes.json();
      if (!connRes.ok) {
        throw new Error(connData.detail || "Failed to connect to Subsonic.");
      }

      connectBtn.textContent = "Syncing...";
      const syncRes = await fetch("/api/subsonic/sync", { method: "POST" });
      const syncData = await syncRes.json();
      if (!syncRes.ok) {
        throw new Error(syncData.detail || "Connected, but failed to sync track list.");
      }
      applyStatus(syncData);
      await runSearch(searchInput.value);
    } catch (err) {
      showError(connectError, err.message || "Connection error.");
    } finally {
      connectBtn.disabled = false;
      connectBtn.textContent = "Connect & Sync";
    }
  });

  syncBtn.addEventListener("click", async () => {
    hideError(connectError);
    syncBtn.disabled = true;
    syncBtn.textContent = "Syncing...";
    try {
      const res = await fetch("/api/subsonic/sync", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Cache sync failed.");
      }
      applyStatus(data);
      await runSearch(searchInput.value);
      if (selectedA) {
        await loadMatches(selectedA);
      }
    } catch (err) {
      showError(connectError, err.message || "Cache sync error.");
    } finally {
      syncBtn.disabled = !isConfigured;
      syncBtn.textContent = "Refresh Cache";
    }
  });

  // --- Recent Jobs Picker ---

  async function loadRecentJobs() {
    try {
      const res = await fetch("/api/jobs?limit=30");
      if (!res.ok) return;
      const jobs = await res.json();
      if (!Array.isArray(jobs) || jobs.length === 0) {
        recentJobsCard.classList.add("hidden");
        recentJobsSelect.innerHTML = "";
        return;
      }

      const prevSelected = recentJobsSelect.value;
      recentJobsSelect.innerHTML = "";
      jobs.forEach((job) => {
        const opt = document.createElement("option");
        opt.value = job.job_id;
        const when = formatTimestamp(job.created_at);
        opt.textContent = `[${job.status}] ${job.label_a} vs ${job.label_b} — ${when}`;
        recentJobsSelect.appendChild(opt);
      });
      if (prevSelected && jobs.some((j) => j.job_id === prevSelected)) {
        recentJobsSelect.value = prevSelected;
      }
      recentJobsCard.classList.remove("hidden");
    } catch (_) {
      // Ignore transient errors
    }
  }

  async function openSelectedJob(jobId) {
    if (!jobId) return;
    hideError(compareError);
    openJobBtn.disabled = true;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(jobId)}`);
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Could not load job.");
      }
      stopPreview();
      currentJobId = jobId;
      browserSection.classList.add("hidden");
      hideError(jobError);

      if (data.status === "completed" && data.result) {
        renderResults(jobId, data.result);
      } else if (data.status === "failed") {
        resultsSection.classList.add("hidden");
        progressSection.classList.remove("hidden");
        updateProgress(data.progress || 0, data.stage || "Failed");
        showError(jobError, data.error || "Analysis failed.");
        backFromProgressBtn.classList.remove("hidden");
      } else {
        resultsSection.classList.add("hidden");
        progressSection.classList.remove("hidden");
        backFromProgressBtn.classList.add("hidden");
        updateProgress(data.progress || 0, data.stage || data.status);
        startPolling(jobId);
      }
    } catch (err) {
      showError(compareError, err.message || "Failed to open job.");
    } finally {
      openJobBtn.disabled = false;
    }
  }

  openJobBtn.addEventListener("click", () => openSelectedJob(recentJobsSelect.value));
  refreshJobsBtn.addEventListener("click", loadRecentJobs);
  deleteRecentBtn.addEventListener("click", async () => {
    const id = recentJobsSelect.value;
    if (!id) return;
    try {
      await fetch(`/api/jobs/${encodeURIComponent(id)}`, { method: "DELETE" });
    } catch (_) {}
    await loadRecentJobs();
  });

  // --- Preview Playback ---

  function refreshTrackLists() {
    renderTrackList(searchResults, lastSearchTracks, { emptyText: "No matching tracks in cache." });
    renderTrackList(matchesResults, lastMatchTracks, {
      emptyText: selectedA
        ? "No similar titles found in cache. Try searching on the left for B."
        : "No track selected yet.",
      preferB: true,
    });
  }

  function stopPreview() {
    previewAudio.pause();
    previewAudio.removeAttribute("src");
    previewTrackId = null;
    previewBar.classList.add("hidden");
    refreshTrackLists();
  }

  function togglePreview(track) {
    if (!isConfigured) {
      showError(connectError, "Connect to your Subsonic server first to preview tracks.");
      return;
    }
    if (previewTrackId === track.id) {
      if (previewAudio.paused) {
        previewAudio.play().catch(() => {});
      } else {
        previewAudio.pause();
      }
      refreshTrackLists();
      return;
    }

    previewTrackId = track.id;
    previewTitle.textContent = track.title;
    previewSub.textContent = [track.artist, track.album, track.year].filter(Boolean).join(" • ");
    previewBar.classList.remove("hidden");
    previewAudio.src = `/api/subsonic/stream/${encodeURIComponent(track.id)}`;
    previewAudio.play().catch(() => {});
    refreshTrackLists();
  }

  previewAudio.addEventListener("play", refreshTrackLists);
  previewAudio.addEventListener("pause", refreshTrackLists);
  previewAudio.addEventListener("ended", refreshTrackLists);
  previewCloseBtn.addEventListener("click", stopPreview);

  // --- Selection & Search ---

  function updateCompareButton() {
    const ready = isConfigured && selectedA && selectedB && selectedA.id !== selectedB.id;
    compareBtn.disabled = !ready;
  }

  function renderSelectionSlots() {
    if (selectedA) {
      slotA.classList.add("selected");
      clearABtn.classList.remove("hidden");
      labelAInput.classList.remove("hidden");
      selectedAInfo.className = "";
      selectedAInfo.innerHTML = `
        <div class="slot-title">${escapeHtml(selectedA.title)}</div>
        <div class="slot-meta">${escapeHtml([selectedA.artist, selectedA.album, selectedA.year].filter(Boolean).join(" • "))} (${formatTime(selectedA.duration)})</div>`;
    } else {
      slotA.classList.remove("selected");
      clearABtn.classList.add("hidden");
      labelAInput.classList.add("hidden");
      selectedAInfo.className = "slot-empty";
      selectedAInfo.textContent = "Search below and choose a recording for A";
    }

    if (selectedB) {
      slotB.classList.add("selected");
      clearBBtn.classList.remove("hidden");
      labelBInput.classList.remove("hidden");
      selectedBInfo.className = "";
      selectedBInfo.innerHTML = `
        <div class="slot-title">${escapeHtml(selectedB.title)}</div>
        <div class="slot-meta">${escapeHtml([selectedB.artist, selectedB.album, selectedB.year].filter(Boolean).join(" • "))} (${formatTime(selectedB.duration)})</div>`;
    } else {
      slotB.classList.remove("selected");
      clearBBtn.classList.add("hidden");
      labelBInput.classList.add("hidden");
      selectedBInfo.className = "slot-empty";
      selectedBInfo.textContent = "Choose a matching version (or search) for B";
    }
    updateCompareButton();
  }

  function pickTrack(side, track) {
    hideError(compareError);
    if (side === "a") {
      selectedA = track;
      labelAInput.value = formatDefaultLabel(track);
      if (selectedB && selectedB.id === track.id) {
        selectedB = null;
        labelBInput.value = "";
      }
      loadMatches(track);
    } else {
      selectedB = track;
      labelBInput.value = formatDefaultLabel(track);
      if (selectedA && selectedA.id === track.id) {
        selectedA = null;
        labelAInput.value = "";
      }
    }
    renderSelectionSlots();
    renderTrackList(searchResults, lastSearchTracks, { emptyText: "No matching tracks in cache." });
    renderTrackList(matchesResults, lastMatchTracks, {
      emptyText: selectedA ? "No similar titles found in cache. Try searching on the left for B." : "No track selected yet.",
      preferB: true,
    });
  }

  clearABtn.addEventListener("click", () => {
    selectedA = null;
    labelAInput.value = "";
    lastMatchTracks = [];
    matchesCount.textContent = "";
    matchesSubtitle.textContent = "Select Recording A to automatically find other performances of the same track.";
    renderSelectionSlots();
    renderTrackList(searchResults, lastSearchTracks, { emptyText: "No matching tracks in cache." });
    renderTrackList(matchesResults, [], { emptyText: "No track selected yet.", preferB: true });
  });

  clearBBtn.addEventListener("click", () => {
    selectedB = null;
    labelBInput.value = "";
    renderSelectionSlots();
    renderTrackList(searchResults, lastSearchTracks, { emptyText: "No matching tracks in cache." });
    renderTrackList(matchesResults, lastMatchTracks, { emptyText: "No similar titles found in cache.", preferB: true });
  });

  function renderTrackList(container, tracks, { emptyText, preferB = false } = {}) {
    if (!tracks || tracks.length === 0) {
      container.innerHTML = `<div class="empty-state">${escapeHtml(emptyText || "No tracks found.")}</div>`;
      return;
    }

    container.innerHTML = "";
    tracks.forEach((t) => {
      const isA = selectedA && selectedA.id === t.id;
      const isB = selectedB && selectedB.id === t.id;
      const row = document.createElement("div");
      row.className = `track-row${isA ? " is-a" : ""}${isB ? " is-b" : ""}`;

      const subParts = [t.artist, t.album, t.year].filter(Boolean);
      const formatPill = [t.suffix ? t.suffix.toUpperCase() : "", t.bitRate ? `${t.bitRate}k` : ""]
        .filter(Boolean)
        .join(" ");

      const info = document.createElement("div");
      info.className = "track-info";
      info.innerHTML = `
        <div class="track-title" title="${escapeHtml(t.title)}">${escapeHtml(t.title)}</div>
        <div class="track-sub" title="${escapeHtml(subParts.join(" • "))}">${escapeHtml(subParts.join(" • "))}</div>`;

      const right = document.createElement("div");
      right.className = "track-meta-right";

      if (t.duration) {
        const dur = document.createElement("span");
        dur.className = "pill";
        dur.textContent = formatTime(t.duration);
        right.appendChild(dur);
      }
      if (formatPill) {
        const fmt = document.createElement("span");
        fmt.className = "pill";
        fmt.textContent = formatPill;
        right.appendChild(fmt);
      }

      const isPreviewPlaying = previewTrackId === t.id && !previewAudio.paused;
      const previewBtn = document.createElement("button");
      previewBtn.type = "button";
      previewBtn.className = `preview-btn${isPreviewPlaying ? " is-playing" : ""}`;
      previewBtn.title = isPreviewPlaying ? "Pause preview" : "Preview track";
      previewBtn.textContent = isPreviewPlaying ? "❚❚" : "▶";
      previewBtn.addEventListener("click", () => togglePreview(t));
      right.appendChild(previewBtn);

      if (!preferB) {
        const btnA = document.createElement("button");
        btnA.type = "button";
        btnA.className = `pick-btn${isA ? " active-a" : ""}`;
        btnA.textContent = isA ? "A ✓" : "Set A";
        btnA.addEventListener("click", () => pickTrack("a", t));
        right.appendChild(btnA);
      }

      const btnB = document.createElement("button");
      btnB.type = "button";
      btnB.className = `pick-btn${isB ? " active-b" : ""}`;
      btnB.textContent = isB ? "B ✓" : "Set B";
      btnB.addEventListener("click", () => pickTrack("b", t));
      right.appendChild(btnB);

      row.appendChild(info);
      row.appendChild(right);
      container.appendChild(row);
    });
  }

  async function runSearch(query) {
    if (cachedTracksCount === 0) {
      searchCount.textContent = "";
      searchResults.innerHTML = `<div class="empty-state">Connect and sync your Subsonic library to search cached tracks.</div>`;
      return;
    }
    try {
      const res = await fetch(`/api/subsonic/tracks?q=${encodeURIComponent(query || "")}&limit=100`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Search failed.");
      lastSearchTracks = data.tracks || [];
      searchCount.textContent =
        data.total > lastSearchTracks.length
          ? `Showing ${lastSearchTracks.length} of ${data.total.toLocaleString()}`
          : `${data.total.toLocaleString()} found`;
      renderTrackList(searchResults, lastSearchTracks, { emptyText: "No matching tracks in cache." });
    } catch (err) {
      searchResults.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  async function loadMatches(track) {
    matchesSubtitle.textContent = `Candidates matching "${track.title}"`;
    matchesCount.textContent = "Searching...";
    try {
      const res = await fetch(`/api/subsonic/tracks/${encodeURIComponent(track.id)}/matches?limit=50`);
      const data = await res.json();
      if (!res.ok) throw new Error(data.detail || "Could not load matching versions.");
      lastMatchTracks = Array.isArray(data) ? data : [];
      matchesCount.textContent = `${lastMatchTracks.length} match${lastMatchTracks.length === 1 ? "" : "es"}`;
      renderTrackList(matchesResults, lastMatchTracks, {
        emptyText: "No close title matches found in cache. You can still pick any track as B on the left.",
        preferB: true,
      });
    } catch (err) {
      matchesCount.textContent = "";
      matchesResults.innerHTML = `<div class="empty-state">${escapeHtml(err.message)}</div>`;
    }
  }

  searchInput.addEventListener("input", () => {
    clearTimeout(searchDebounce);
    searchDebounce = setTimeout(() => runSearch(searchInput.value), 160);
  });

  // --- Compare & Poll ---

  compareBtn.addEventListener("click", async () => {
    hideError(compareError);
    if (!selectedA || !selectedB) return;

    compareBtn.disabled = true;
    try {
      const res = await fetch("/api/compare", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          track_id_a: selectedA.id,
          track_id_b: selectedB.id,
          label_a: labelAInput.value.trim() || formatDefaultLabel(selectedA),
          label_b: labelBInput.value.trim() || formatDefaultLabel(selectedB),
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        throw new Error(data.detail || "Failed to start comparison.");
      }

      currentJobId = data.job_id;
      stopPreview();
      browserSection.classList.add("hidden");
      resultsSection.classList.add("hidden");
      progressSection.classList.remove("hidden");
      backFromProgressBtn.classList.add("hidden");
      hideError(jobError);
      updateProgress(4, "Queued for download and analysis");
      startPolling(currentJobId);
    } catch (err) {
      showError(compareError, err.message || "Could not start comparison.");
      updateCompareButton();
    }
  });

  backFromProgressBtn.addEventListener("click", resetToBrowser);

  function updateProgress(pct, stage) {
    progressPct.textContent = `${pct}%`;
    progressBarFill.style.width = `${pct}%`;
    progressStage.textContent = stage;
  }

  function startPolling(jobId) {
    stopPolling();
    const poll = async () => {
      try {
        const res = await fetch(`/api/jobs/${jobId}`);
        const data = await res.json();
        if (!res.ok) {
          throw new Error(data.detail || "Could not fetch job status.");
        }
        updateProgress(data.progress || 0, data.stage || data.status);

        if (data.status === "completed" && data.result) {
          stopPolling();
          renderResults(jobId, data.result);
        } else if (data.status === "failed") {
          stopPolling();
          showError(jobError, data.error || "Analysis failed.");
          backFromProgressBtn.classList.remove("hidden");
        }
      } catch (err) {
        stopPolling();
        showError(jobError, err.message || "Polling error.");
        backFromProgressBtn.classList.remove("hidden");
      }
    };
    poll();
    pollTimer = setInterval(poll, 1500);
  }

  function stopPolling() {
    if (pollTimer) {
      clearInterval(pollTimer);
      pollTimer = null;
    }
  }

  // --- Dual Audio Player ---

  function setSoloMode(mode) {
    soloBtns.forEach((btn) => btn.classList.toggle("active", btn.dataset.mode === mode));
    audioA.muted = mode === "b";
    audioB.muted = mode === "a";
  }

  soloBtns.forEach((btn) => {
    btn.addEventListener("click", () => setSoloMode(btn.dataset.mode));
  });

  function updatePlayButton() {
    const anyPlaying = !audioA.paused || !audioB.paused;
    playPauseBtn.textContent = anyPlaying ? "Pause" : "Play Active";
  }

  playPauseBtn.addEventListener("click", () => {
    stopSequence();
    const anyPlaying = !audioA.paused || !audioB.paused;
    if (anyPlaying) {
      audioA.pause();
      audioB.pause();
    } else {
      audioA.play().catch(() => {});
      audioB.play().catch(() => {});
    }
    updatePlayButton();
  });

  audioA.addEventListener("play", updatePlayButton);
  audioA.addEventListener("pause", updatePlayButton);
  audioB.addEventListener("play", updatePlayButton);
  audioB.addEventListener("pause", updatePlayButton);

  audioA.addEventListener("timeupdate", () => {
    timeReadoutA.textContent = formatTime(audioA.currentTime);
  });
  audioB.addEventListener("timeupdate", () => {
    timeReadoutB.textContent = formatTime(audioB.currentTime);
  });

  function stopSequence() {
    if (seqTimer) {
      clearTimeout(seqTimer);
      seqTimer = null;
    }
    seqState = null;
    updateHighlightSeqUI();
  }

  function updateHighlightSeqUI() {
    const cards = highlightsList.querySelectorAll(".highlight-item");
    cards.forEach((card, idx) => {
      const btn = card.querySelector(".highlight-seq-btn");
      const status = card.querySelector(".highlight-status");
      const active = seqState && seqState.index === idx;
      card.classList.toggle("is-seq-playing", Boolean(active));
      if (btn) {
        btn.classList.toggle("is-active", Boolean(active));
        btn.textContent = active ? "Stop" : "Play A → B";
      }
      if (status) {
        status.textContent = active ? (seqState.phase === "a" ? "Playing A..." : "Playing B...") : "";
      }
    });
  }

  function playHighlightSequence(highlight, index) {
    if (seqState && seqState.index === index) {
      stopSequence();
      audioA.pause();
      audioB.pause();
      return;
    }

    stopSequence();
    const snippetSec = Math.max(3, Number(abSnippetSelect?.value) || 8);
    const leadIn = 2.0;
    const startA = Math.max(0, Number(highlight.time_a_sec) - leadIn);
    const startB = Math.max(0, Number(highlight.time_b_sec) - leadIn);

    // Phase 1: Play Recording A soloed
    seqState = { index, phase: "a" };
    updateHighlightSeqUI();
    audioB.pause();
    setSoloMode("a");
    audioA.currentTime = startA;
    timeReadoutA.textContent = formatTime(startA);
    audioA.play().catch(() => {});

    seqTimer = setTimeout(() => {
      if (!seqState || seqState.index !== index) return;
      // Phase 2: Switch to Recording B soloed
      audioA.pause();
      seqState = { index, phase: "b" };
      updateHighlightSeqUI();
      setSoloMode("b");
      audioB.currentTime = startB;
      timeReadoutB.textContent = formatTime(startB);
      audioB.play().catch(() => {});

      seqTimer = setTimeout(() => {
        if (!seqState || seqState.index !== index) return;
        audioB.pause();
        stopSequence();
      }, snippetSec * 1000);
    }, snippetSec * 1000);
  }

  function seekAligned(timeA, timeB, autoPlay = true) {
    stopSequence();
    audioA.currentTime = Math.max(0, Number(timeA) || 0);
    audioB.currentTime = Math.max(0, Number(timeB) || 0);
    timeReadoutA.textContent = formatTime(timeA);
    timeReadoutB.textContent = formatTime(timeB);
    if (autoPlay) {
      audioA.play().catch(() => {});
      audioB.play().catch(() => {});
    }
  }

  // --- Charts & Results ---

  function destroyCharts() {
    charts.forEach((c) => c.destroy());
    charts = [];
  }

  let overlayObjectUrl = null;

  function stopOverlay() {
    overlayAudio.pause();
    overlayAudio.removeAttribute("src");
    if (overlayObjectUrl) {
      URL.revokeObjectURL(overlayObjectUrl);
      overlayObjectUrl = null;
    }
    overlayBar.classList.add("hidden");
  }

  overlayCloseBtn.addEventListener("click", stopOverlay);

  async function playHighlightOverlay(highlight) {
    if (!currentJobId) return;
    stopSequence();
    audioA.pause();
    audioB.pause();
    if (overlayObjectUrl) {
      URL.revokeObjectURL(overlayObjectUrl);
      overlayObjectUrl = null;
    }
    const snippetSec = Math.max(3, Number(abSnippetSelect?.value) || 8);
    const startA = Math.max(0, Number(highlight.time_a_sec) - 2.0);
    const startB = Math.max(0, Number(highlight.time_b_sec) - 2.0);
    overlayCaption.textContent = `Generating tempo-matched L/R overlay (${snippetSec}s)...`;
    overlayBar.classList.remove("hidden");

    const url = `/api/audio/${currentJobId}/overlay?start_a=${startA.toFixed(2)}&start_b=${startB.toFixed(2)}&duration=${snippetSec}&mode=mix`;
    try {
      const res = await fetch(url);
      if (!res.ok) {
        let detail = `HTTP ${res.status}`;
        try {
          const err = await res.json();
          if (err.detail) detail = err.detail;
        } catch (_) {}
        throw new Error(detail);
      }
      const blob = await res.blob();
      overlayObjectUrl = URL.createObjectURL(blob);
      overlayAudio.src = overlayObjectUrl;
      overlayCaption.textContent = `A ${formatTime(startA)} (left ear) vs tempo-matched B ${formatTime(startB)} (right ear) • ${snippetSec}s`;
      await overlayAudio.play().catch(() => {});
    } catch (err) {
      overlayCaption.textContent = `Overlay failed: ${err.message || "unknown error"}`;
    }
  }

  function renderSummary(result) {
    const s = result.summary;
    const st = result.stereo || {};
    const tuningA = s.tuning_offset_a_cents !== null ? `${s.tuning_offset_a_cents > 0 ? "+" : ""}${s.tuning_offset_a_cents}¢` : "—";
    const tuningB = s.tuning_offset_b_cents !== null ? `${s.tuning_offset_b_cents > 0 ? "+" : ""}${s.tuning_offset_b_cents}¢` : "—";
    const widthText = st.width_a != null && st.width_b != null ? `${st.width_a.toFixed(2)} / ${st.width_b.toFixed(2)}` : "—";
    const revText = st.reverb_decay_a_sec != null && st.reverb_decay_b_sec != null ? `${st.reverb_decay_a_sec.toFixed(1)}s / ${st.reverb_decay_b_sec.toFixed(1)}s` : "—";

    const cards = [
      {
        label: "Duration (A / B)",
        value: `${formatTime(s.duration_a_sec)} / ${formatTime(s.duration_b_sec)}`,
        sub: `${escapeHtml(result.label_a)} vs ${escapeHtml(result.label_b)}`,
        help: "Total length of each recording. Large differences may indicate different tempos or a skipped/added repeat.",
      },
      {
        label: "Overall Tempo Ratio",
        value: `${s.overall_tempo_ratio_pct.toFixed(1)}%`,
        sub: `Avg |diff|: ${s.mean_abs_tempo_diff_pct.toFixed(1)}% • Rubato σ: ${(s.rubato_volatility_pct || 0).toFixed(1)}%`,
        help: "Speed of B relative to A. >100% = B is faster; <100% = B is slower. Higher Rubato σ means more elastic phrasing differences.",
      },
      {
        label: "Dynamic Range (A / B)",
        value: `${(s.dynamic_range_a_db || 0).toFixed(1)} / ${(s.dynamic_range_b_db || 0).toFixed(1)} dB`,
        sub: `Crest: ${(s.crest_factor_a_db || 0).toFixed(1)} / ${(s.crest_factor_b_db || 0).toFixed(1)} dB`,
        help: "Loudness spread (p95−p5). Higher dB = wider contrast between soft and loud passages. Higher crest = punchier peaks.",
      },
      {
        label: "Loudness Δ (B − A)",
        value: `${s.mean_loudness_delta_db >= 0 ? "+" : ""}${s.mean_loudness_delta_db.toFixed(2)} dB`,
        sub: `Max |Δ|: ${s.max_abs_loudness_delta_db.toFixed(1)} dB`,
        help: "Normalized relative volume difference (mastering bias removed). Positive = B plays louder in that phrase relative to its own average.",
      },
      {
        label: "Brightness Δ",
        value: `${s.mean_brightness_delta_hz >= 0 ? "+" : ""}${s.mean_brightness_delta_hz.toFixed(0)} Hz`,
        sub: "Spectral centroid (B − A)",
        help: "Average tonal color balance. Positive = B sounds brighter/crisper; negative = B sounds warmer/darker.",
      },
      {
        label: "HPSS Percussive %",
        value: `${(s.percussive_ratio_a_pct || 0).toFixed(1)}% / ${(s.percussive_ratio_b_pct || 0).toFixed(1)}%`,
        sub: `Articulation Δ: ${(s.mean_articulation_delta || 0) >= 0 ? "+" : ""}${(s.mean_articulation_delta || 0).toFixed(2)}`,
        help: "Share of sharp attack energy vs sustained resonance. Higher = crisper articulation / less pedal; positive Δ = B has sharper attacks.",
      },
      {
        label: "Silence / Breath %",
        value: `${(s.silence_ratio_a_pct || 0).toFixed(1)}% / ${(s.silence_ratio_b_pct || 0).toFixed(1)}%`,
        sub: "Frames < −35 dB vs median",
        help: "Share of near-silent moments. Higher = longer pauses, caesuras, or drier acoustic decay between phrases.",
      },
      {
        label: "Key Agreement",
        value: `${(s.key_match_pct || 0).toFixed(0)}%`,
        sub: `Changes: ${s.key_changes_a || 0} / ${s.key_changes_b || 0} • Conf: ${(s.mean_key_confidence_a || 0).toFixed(2)} / ${(s.mean_key_confidence_b || 0).toFixed(2)}`,
        help: "How often both recordings share the same detected tonal center. Lower confidence signals chromatic or ambiguous passages.",
      },
      {
        label: "Tuning vs A=440",
        value: `${tuningA} / ${tuningB}`,
        sub: "A / B offset in cents",
        help: "Estimated pitch center vs A=440 Hz (100¢ = 1 semitone). Modern orchestras often sit +5 to +20¢; period ensembles near −100¢.",
      },
      {
        label: "Stereo Width / Reverb",
        value: widthText,
        sub: `RT60 est: ${revText}`,
        help: "Width 0 = mono, 1 = wide stereo stage. RT60 estimates hall decay time in seconds—higher means a more resonant acoustic.",
      },
    ];

    summaryGrid.innerHTML = cards
      .map(
        (c) => `
        <div class="stat-card">
          <div class="stat-label">${c.label}</div>
          <div class="stat-value">${c.value}</div>
          <div class="stat-sub">${c.sub}</div>
          <div class="stat-help">${c.help}</div>
        </div>`
      )
      .join("");
  }

  function renderSections(result) {
    if (!result.sections || result.sections.length === 0) {
      sectionsCard.classList.add("hidden");
      return;
    }
    sectionsCard.classList.remove("hidden");
    sectionsTableBody.innerHTML = "";
    result.sections.forEach((sec) => {
      const tr = document.createElement("tr");
      const rit = sec.ritardando_delta_pct || 0;
      const ritText = `${rit >= 0 ? "+" : ""}${rit.toFixed(1)}%`;
      tr.innerHTML = `
        <td><strong>${escapeHtml(sec.label)}</strong></td>
        <td>${formatTime(sec.start_a_sec)} – ${formatTime(sec.end_a_sec)}</td>
        <td>${sec.avg_tempo_ratio_pct.toFixed(1)}%</td>
        <td>${sec.avg_loudness_delta_db >= 0 ? "+" : ""}${sec.avg_loudness_delta_db.toFixed(1)} dB</td>
        <td>${sec.avg_brightness_delta_hz >= 0 ? "+" : ""}${sec.avg_brightness_delta_hz.toFixed(0)} Hz</td>
        <td>${ritText}</td>
        <td>${escapeHtml(sec.dominant_key_a)} / ${escapeHtml(sec.dominant_key_b)}</td>`;
      tr.addEventListener("click", () => seekAligned(sec.start_a_sec, sec.start_b_sec, true));
      sectionsTableBody.appendChild(tr);
    });
  }

  function renderGroupedBarChart(canvasId, labels, dataA, dataB, labelA, labelB, unit) {
    const ctx = document.getElementById(canvasId).getContext("2d");
    const chart = new Chart(ctx, {
      type: "bar",
      data: {
        labels,
        datasets: [
          { label: labelA, data: dataA, backgroundColor: "rgba(45, 91, 227, 0.75)", borderRadius: 4 },
          { label: labelB, data: dataB, backgroundColor: "rgba(217, 119, 6, 0.75)", borderRadius: 4 },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: {
          legend: { position: "top" },
          tooltip: {
            callbacks: {
              label: (item) => `${item.dataset.label}: ${Number(item.raw).toFixed(1)}${unit}`,
            },
          },
        },
        scales: {
          y: {
            beginAtZero: true,
            ticks: { callback: (v) => `${v}${unit}` },
          },
        },
      },
    });
    charts.push(chart);
  }

  function renderHighlights(result) {
    if (!result.highlights || result.highlights.length === 0) {
      highlightsList.innerHTML = `<p class="muted small">No major divergence highlights exceeded the threshold.</p>`;
      return;
    }

    const labels = {
      tempo_faster: "B Faster",
      tempo_slower: "B Slower",
      louder: "B Louder",
      quieter: "B Quieter",
      brightness: "Brightness",
    };

    highlightsList.innerHTML = "";
    result.highlights.forEach((h, idx) => {
      const card = document.createElement("div");
      card.className = "highlight-item";
      card.innerHTML = `
        <div>
          <div class="highlight-top">
            <span class="highlight-kind">${labels[h.kind] || h.kind}</span>
            <span class="highlight-time">A ${formatTime(h.time_a_sec)} • B ${formatTime(h.time_b_sec)}</span>
          </div>
          <div class="highlight-desc">${escapeHtml(h.description)}</div>
        </div>
        <div class="highlight-actions">
          <button type="button" class="highlight-seq-btn">Play A → B</button>
          <button type="button" class="highlight-overlay-btn" title="A in left ear, tempo-matched B in right ear">Overlay L/R</button>
          <button type="button" class="highlight-jump-btn">Jump</button>
          <span class="highlight-status"></span>
        </div>`;

      card.querySelector(".highlight-seq-btn").addEventListener("click", () => {
        playHighlightSequence(h, idx);
      });
      card.querySelector(".highlight-overlay-btn").addEventListener("click", () => {
        playHighlightOverlay(h);
      });
      card.querySelector(".highlight-jump-btn").addEventListener("click", () => {
        seekAligned(h.time_a_sec, h.time_b_sec, true);
      });
      highlightsList.appendChild(card);
    });
  }

  function createLineChart(canvasId, series, values, { label, color, baseline, unit }) {
    const ctx = document.getElementById(canvasId).getContext("2d");
    const labels = series.time_a_sec.map((t) => formatTime(t));
    const baselineData = series.time_a_sec.map(() => baseline);

    const chart = new Chart(ctx, {
      type: "line",
      data: {
        labels,
        datasets: [
          {
            label,
            data: values,
            borderColor: color,
            backgroundColor: `${color}18`,
            borderWidth: 2,
            pointRadius: 0,
            pointHoverRadius: 5,
            fill: false,
            tension: 0.2,
          },
          {
            label: "Baseline",
            data: baselineData,
            borderColor: "#9aa5b5",
            borderWidth: 1,
            borderDash: [5, 5],
            pointRadius: 0,
            fill: false,
          },
        ],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: {
          mode: "index",
          intersect: false,
        },
        plugins: {
          legend: { display: false },
          tooltip: {
            callbacks: {
              title: (items) => {
                const idx = items[0].dataIndex;
                return `A: ${formatTime(series.time_a_sec[idx])} | B: ${formatTime(series.time_b_sec[idx])}`;
              },
              label: (item) => {
                if (item.datasetIndex === 1) return null;
                return `${label}: ${Number(item.raw).toFixed(unit === "Hz" ? 0 : 1)} ${unit}`;
              },
            },
          },
        },
        scales: {
          x: {
            ticks: { maxTicksLimit: 12 },
          },
          y: {
            ticks: {
              callback: (v) => `${v}${unit === "%" ? "%" : ""}`,
            },
          },
        },
        onClick: (_event, elements) => {
          if (elements && elements.length > 0) {
            const idx = elements[0].index;
            seekAligned(series.time_a_sec[idx], series.time_b_sec[idx], true);
          }
        },
      },
    });
    charts.push(chart);
  }

  function renderKeyTimeline(result) {
    keyColA.textContent = `Key (${result.label_a})`;
    keyColB.textContent = `Key (${result.label_b})`;
    keyTableBody.innerHTML = "";

    const series = result.series;
    result.key_timeline.forEach((seg) => {
      const tr = document.createElement("tr");
      const matched = seg.key_a === seg.key_b;
      tr.innerHTML = `
        <td>${formatTime(seg.start_sec)} – ${formatTime(seg.end_sec)}</td>
        <td>${escapeHtml(seg.key_a)} <span class="muted">(${seg.confidence_a.toFixed(2)})</span></td>
        <td>${escapeHtml(seg.key_b)} <span class="muted">(${seg.confidence_b.toFixed(2)})</span></td>
        <td class="${matched ? "match-yes" : "match-no"}">${matched ? "Yes" : "Differs"}</td>`;

      tr.addEventListener("click", () => {
        let bestIdx = 0;
        let bestDiff = Infinity;
        for (let i = 0; i < series.time_a_sec.length; i++) {
          const d = Math.abs(series.time_a_sec[i] - seg.start_sec);
          if (d < bestDiff) {
            bestDiff = d;
            bestIdx = i;
          }
        }
        seekAligned(series.time_a_sec[bestIdx], series.time_b_sec[bestIdx], true);
      });
      keyTableBody.appendChild(tr);
    });
  }

  function renderRepeats(result) {
    if (!result.repeat_flags || result.repeat_flags.length === 0) {
      repeatsCard.classList.add("hidden");
      return;
    }
    repeatsCard.classList.remove("hidden");
    repeatsList.innerHTML = "";
    result.repeat_flags.forEach((flag) => {
      const div = document.createElement("div");
      div.className = "repeat-item";
      const label = flag.kind === "plateau" ? "Plateau (possible extra repeat in A)" : "Jump (possible skipped repeat in B)";
      div.innerHTML = `
        <span><strong>${label}</strong> — A: ${formatTime(flag.start_a_sec)}–${formatTime(flag.end_a_sec)} | B: ${formatTime(flag.start_b_sec)}–${formatTime(flag.end_b_sec)}</span>
        <span class="muted">slope ${flag.avg_dt_ratio}</span>`;
      div.addEventListener("click", () => seekAligned(flag.start_a_sec, flag.start_b_sec, true));
      repeatsList.appendChild(div);
    });
  }

  function renderResults(jobId, result) {
    progressSection.classList.add("hidden");
    resultsSection.classList.remove("hidden");

    resultsHeading.textContent = `${result.label_a} vs ${result.label_b}`;
    playerLabelA.textContent = result.label_a;
    playerLabelB.textContent = result.label_b;
    audioCaptionA.textContent = `Recording A — ${result.label_a}`;
    audioCaptionB.textContent = `Recording B — ${result.label_b}`;

    audioA.src = `/api/audio/${jobId}/a`;
    audioB.src = `/api/audio/${jobId}/b`;
    setSoloMode("a");

    renderSummary(result);
    renderHighlights(result);
    renderSections(result);

    destroyCharts();
    createLineChart("tempo-chart", result.series, result.series.tempo_ratio_pct, {
      label: "Tempo Ratio",
      color: "#2d5be3",
      baseline: 100,
      unit: "%",
    });
    createLineChart("drift-chart", result.series, result.series.time_drift_sec || [], {
      label: "Time Drift (B − A)",
      color: "#7c3aed",
      baseline: 0,
      unit: "s",
    });
    createLineChart("rubato-chart", result.series, result.series.rubato_volatility_pct || [], {
      label: "Rubato Volatility (15s σ)",
      color: "#0891b2",
      baseline: 0,
      unit: "%",
    });
    createLineChart("loudness-chart", result.series, result.series.loudness_delta_db, {
      label: "Loudness Delta (B − A)",
      color: "#15803d",
      baseline: 0,
      unit: "dB",
    });
    createLineChart("brightness-chart", result.series, result.series.brightness_delta_hz, {
      label: "Brightness Delta (B − A)",
      color: "#d97706",
      baseline: 0,
      unit: "Hz",
    });
    createLineChart("hpss-chart", result.series, result.series.hpss_delta_pct || [], {
      label: "HPSS Percussive Δ (B − A)",
      color: "#db2777",
      baseline: 0,
      unit: "%",
    });

    if (result.band_balance && result.band_balance.length > 0) {
      renderGroupedBarChart(
        "bands-chart",
        result.band_balance.map((b) => b.label),
        result.band_balance.map((b) => b.pct_a),
        result.band_balance.map((b) => b.pct_b),
        result.label_a,
        result.label_b,
        "%"
      );
    }

    if (result.loudness_histogram) {
      renderGroupedBarChart(
        "histogram-chart",
        result.loudness_histogram.bin_labels,
        result.loudness_histogram.pct_a,
        result.loudness_histogram.pct_b,
        result.label_a,
        result.label_b,
        "%"
      );
    }

    renderKeyTimeline(result);
    renderRepeats(result);
  }

  function resetToBrowser() {
    stopSequence();
    stopOverlay();
    stopPolling();
    destroyCharts();
    audioA.pause();
    audioB.pause();
    audioA.removeAttribute("src");
    audioB.removeAttribute("src");
    currentJobId = null;
    resultsSection.classList.add("hidden");
    progressSection.classList.add("hidden");
    browserSection.classList.remove("hidden");
    hideError(compareError);
    hideError(jobError);
    updateCompareButton();
    loadRecentJobs();
  }

  exportLlmBtn.addEventListener("click", () => {
    if (!currentJobId) return;
    window.location.href = `/api/jobs/${encodeURIComponent(currentJobId)}/export-llm`;
  });

  copyLlmBtn.addEventListener("click", async () => {
    if (!currentJobId) return;
    const orig = copyLlmBtn.textContent;
    try {
      const res = await fetch(`/api/jobs/${encodeURIComponent(currentJobId)}/export-llm`);
      if (!res.ok) throw new Error("Failed to fetch export JSON.");
      const text = await res.text();
      await navigator.clipboard.writeText(text);
      copyLlmBtn.textContent = "Copied!";
    } catch (_) {
      copyLlmBtn.textContent = "Copy failed";
    } finally {
      setTimeout(() => {
        copyLlmBtn.textContent = orig;
      }, 1800);
    }
  });

  newCompareBtn.addEventListener("click", resetToBrowser);

  deleteJobBtn.addEventListener("click", async () => {
    if (!currentJobId) return;
    try {
      await fetch(`/api/jobs/${currentJobId}`, { method: "DELETE" });
    } catch (_) {
      // Ignore cleanup errors
    }
    resetToBrowser();
  });

  // Boot
  renderSelectionSlots();
  loadStatus();
  loadRecentJobs();
})();
