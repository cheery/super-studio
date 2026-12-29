/* Super Studio 3-Lens Frontend: Composer & Lyrics, Provenance Graph, Mixer + WebAudio FX Rack */
(() => {
  "use strict";

  const state = {
    data: null,
    activeLens: "composer",
    selectedPhraseId: null,
    selectedVoiceId: null,
    selectedRealizationId: null,
    selectedTrackId: null,
    selectedLaneId: null,
    selectedClipRef: null, // { trackId, clipId }
    selectedAutoRef: null, // { trackId, autoId }
    selectedBoardId: null,
    selectedNodeId: null,
    selectedChannelId: null,
    phraseRendersOpen: false,
    selectionRestored: false,
    lastArrangementRender: null, // { nodeId, audioUrl, label, warnings, unmapped }
    refreshingNodeIds: new Set(),
    showUnnamedNodes: false,
    lastAlignment: null,
    pendingSaves: new Map(), // nodeId -> { timer, payload }
    isDraggingControl: false,
    deferredRenderAfterDrag: false,
    dragGraph: null,
    dragClip: null,
    tracksView: {
      beatWidth: 36,
      headerWidth: 185,
      playheadBeat: null,
    },
    pianoRoll: {
      minPitch: 36,
      maxPitch: 88,
      rowHeight: 16,
      beatWidth: 52,
      snapBeats: 0.5,
      keyWidth: 46,
      selectedNoteIdx: -1,
      playheadBeat: null,
      dragMode: null, // "move" | "resize"
      dragNoteIdx: -1,
      dragStartX: 0,
      dragStartY: 0,
      lastAuditionPitch: null,
      origNote: null,
    },
  };

  // ==================== HTTP API HELPERS ====================

  async function api(method, url, body) {
    const opts = { method, headers: {} };
    if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(url, opts);
    const data = await resp.json().catch(() => ({}));
    if (!resp.ok) {
      const err = new Error(data.error || `HTTP ${resp.status}`);
      err.status = resp.status;
      err.code = data.code || "";
      err.hint = data.hint || "";
      throw err;
    }
    return data;
  }

  let toastTimer = null;
  function showToast(msg, durationMs = 2600) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.remove("hidden");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.add("hidden"), durationMs);
  }

  function setSaveStatus(text, ok = true) {
    const el = document.getElementById("saveStatus");
    el.textContent = text;
    el.className = ok ? "badge badge-ok" : "badge badge-warn";
  }

  // ==================== ZERO-LOSS AUTO-SAVE ====================

  function scheduleNodeSave(nodeId, payload, delayMs = 180) {
    const existing = state.pendingSaves.get(nodeId);
    if (existing) clearTimeout(existing.timer);
    setSaveStatus("Saving…", false);
    const timer = setTimeout(() => flushNodeSave(nodeId), delayMs);
    state.pendingSaves.set(nodeId, { timer, payload: structuredClone(payload) });
  }

  async function flushNodeSave(nodeId) {
    const pending = state.pendingSaves.get(nodeId);
    if (!pending) return;
    clearTimeout(pending.timer);
    state.pendingSaves.delete(nodeId);
    try {
      const res = await api("PUT", `/api/nodes/${encodeURIComponent(nodeId)}`, { payload: pending.payload });
      // BUG-003 fix: preserve typing focus when a debounced background save returns!
      applyServerState(res.state, { preserveFocus: true });
      setSaveStatus(`Saved · ${state.data.nodes.length} nodes`, true);
    } catch (err) {
      setSaveStatus("Save blocked", false);
      showToast(err.message, 4000);
      await refreshState();
    }
  }

  async function flushAllPendingSaves() {
    const ids = Array.from(state.pendingSaves.keys());
    for (const id of ids) {
      await flushNodeSave(id);
    }
  }

  // ==================== GRAPH LOOKUP HELPERS ====================

  function nodesByKind(kind) {
    return (state.data?.nodes || []).filter((n) => n.kind === kind);
  }

  function namedNodesByKind(kind) {
    return (state.data?.nodes || []).filter((n) => n.kind === kind && n.is_named);
  }

  async function promptRenameNode(nodeId, titleHint = "Mikä tämä on?") {
    const node = getNode(nodeId);
    if (!node) return;
    const entered = window.prompt(
      `${titleHint}\n(Nimi dokumentoi solmun ja tekee siitä jaettavan; tyhjä nimi piilottaa yksityiseksi.)`,
      node.name || ""
    );
    if (entered === null) return;
    try {
      await flushAllPendingSaves();
      const res = await api("PATCH", `/api/nodes/${encodeURIComponent(nodeId)}/name`, { name: entered.trim() });
      applyServerState(res.state);
      showToast(entered.trim() ? `Named & shared: "${entered.trim()}"` : `Hidden as private unnamed node`);
    } catch (err) {
      showToast(err.message, 4500);
    }
  }

  function resolveChannelParam(ch, nodeKey, fallbackKey, defVal) {
    const nid = ch.payload?.[nodeKey];
    if (nid) {
      const n = getNode(nid);
      if (n && n.kind === "decimal") return Number(n.payload.value);
    }
    return Number(ch.payload?.[fallbackKey] ?? defVal);
  }

  function resolveChannelFxModules(ch) {
    const fxId = ch.payload?.fx_chain_node_id;
    if (fxId) {
      const fxNode = getNode(fxId);
      if (fxNode && fxNode.kind === "fx_chain") return fxNode.payload.modules || [];
    }
    return ch.payload?.fx || [];
  }

  function getNode(id) {
    return (state.data?.nodes || []).find((n) => n.id === id) || null;
  }

  function nodeDisplayName(n) {
    if (!n) return "";
    return n.name || n.label || n.payload?.name || n.id;
  }

  function phraseDisplayName(p) {
    if (!p) return "";
    return p.name || p.payload?.name || p.label || p.id;
  }

  function voiceDisplayName(v) {
    if (!v) return "";
    return v.name || v.payload?.name || v.label || v.id;
  }

  function getSelectionStorageKey(projectDir = state.data?.project_dir) {
    return projectDir ? `superStudioSelection:${projectDir}` : "superStudioSelection:default";
  }

  function persistSelectionState() {
    if (!state.data?.project_dir) return;
    try {
      sessionStorage.setItem(
        getSelectionStorageKey(state.data.project_dir),
        JSON.stringify({
          activeLens: state.activeLens,
          selectedNodeId: state.selectedNodeId,
          selectedRealizationId: state.selectedRealizationId,
          selectedPhraseId: state.selectedPhraseId,
          selectedVoiceId: state.selectedVoiceId,
          selectedTrackId: state.selectedTrackId,
          selectedBoardId: state.selectedBoardId,
          selectedChannelId: state.selectedChannelId,
          phraseRendersOpen: Boolean(state.phraseRendersOpen),
        })
      );
    } catch (_) {}
  }

  function restoreSelectionState(newState) {
    try {
      const raw = sessionStorage.getItem(getSelectionStorageKey(newState?.project_dir));
      if (!raw) return;
      const saved = JSON.parse(raw);
      if (!saved || typeof saved !== "object") return;
      const validIds = new Set((newState.nodes || []).map((n) => n.id));
      const pick = (id) => (id && validIds.has(id) ? id : null);
      if (pick(saved.selectedPhraseId)) state.selectedPhraseId = saved.selectedPhraseId;
      if (pick(saved.selectedVoiceId)) state.selectedVoiceId = saved.selectedVoiceId;
      if (pick(saved.selectedRealizationId)) state.selectedRealizationId = saved.selectedRealizationId;
      if (pick(saved.selectedTrackId)) state.selectedTrackId = saved.selectedTrackId;
      if (pick(saved.selectedBoardId)) state.selectedBoardId = saved.selectedBoardId;
      if (pick(saved.selectedChannelId)) state.selectedChannelId = saved.selectedChannelId;
      if (pick(saved.selectedNodeId)) state.selectedNodeId = saved.selectedNodeId;
      if (typeof saved.phraseRendersOpen === "boolean") state.phraseRendersOpen = saved.phraseRendersOpen;
      if (["composer", "voices", "tracks", "mixer", "graph"].includes(saved.activeLens)) {
        state.activeLens = saved.activeLens;
        document.querySelectorAll(".lens-btn").forEach((b) => b.classList.toggle("active", b.dataset.lens === state.activeLens));
        document.querySelectorAll(".lens-panel").forEach((p) => p.classList.toggle("active", p.id === `lens-${state.activeLens}`));
      }
    } catch (_) {}
  }

  function resolveRealizationAncestry(realNode) {
    const out = { phraseId: null, voiceId: null, trackId: null, boardId: null, fxChainId: null };
    let cur = realNode;
    const seen = new Set();
    for (let hop = 0; hop < 4 && cur && !seen.has(cur.id); hop++) {
      seen.add(cur.id);
      const inputs = cur.origin?.type === "derivation" ? (cur.origin.inputs || {}) : {};
      if (!out.phraseId && inputs.phrase?.[0] && getNode(inputs.phrase[0])) out.phraseId = inputs.phrase[0];
      if (!out.voiceId && inputs.voice?.[0] && getNode(inputs.voice[0])) out.voiceId = inputs.voice[0];
      if (!out.trackId && inputs.track?.[0] && getNode(inputs.track[0])) out.trackId = inputs.track[0];
      const bdId = inputs.mixer?.[0] || inputs.mix_board?.[0] || inputs.board?.[0];
      if (!out.boardId && bdId && getNode(bdId)) out.boardId = bdId;
      if (!out.fxChainId && inputs.fx_chain?.[0] && getNode(inputs.fx_chain[0])) out.fxChainId = inputs.fx_chain[0];
      const prevSrc = inputs.source?.[0];
      cur = prevSrc ? getNode(prevSrc) : null;
    }
    return out;
  }

  function selectEntity(nodeId, opts = {}) {
    const node = nodeId ? getNode(nodeId) : null;
    if (!node) return;
    state.selectedNodeId = node.id;

    if (node.kind === "realization") {
      state.selectedRealizationId = node.id;
      const anc = resolveRealizationAncestry(node);
      if (anc.phraseId) state.selectedPhraseId = anc.phraseId;
      if (anc.voiceId) state.selectedVoiceId = anc.voiceId;
      if (anc.trackId && !opts.keepTrackSelection) state.selectedTrackId = anc.trackId;
      if (anc.boardId) state.selectedBoardId = anc.boardId;

      if (!opts.keepClipRef) {
        const activeTr = getNode(state.selectedTrackId);
        const matchClip = activeTr
          ? (activeTr.payload.clips || []).find((c) => (c.source_node_id || c.realization_id) === node.id)
          : null;
        if (matchClip) {
          state.selectedClipRef = { trackId: activeTr.id, clipId: matchClip.clip_id };
          state.selectedAutoRef = null;
          if (matchClip.lane_id) state.selectedLaneId = matchClip.lane_id;
          const chKey = normChannelKey(matchClip.channel || "");
          const bd = getNode(state.selectedBoardId);
          if (bd && chKey && chKey !== "master") {
            const matchCh = (bd.payload.channel_ids || [])
              .map((cid) => getNode(cid))
              .find((cn) => cn && cn.kind === "mix_channel" && normChannelKey(cn.payload.channel_key || cn.payload.name) === chKey);
            if (matchCh) state.selectedChannelId = matchCh.id;
          }
        } else if (state.selectedClipRef) {
          const prevTr = getNode(state.selectedClipRef.trackId);
          const prevClip = prevTr ? (prevTr.payload.clips || []).find((c) => c.clip_id === state.selectedClipRef.clipId) : null;
          if (!prevClip || (prevClip.source_node_id || prevClip.realization_id) !== node.id) {
            state.selectedClipRef = null;
          }
        }
      }

      if (anc.fxChainId) {
        const ownerCh = [...nodesByKind("mix_channel"), ...nodesByKind("mix_board")].find(
          (c) => c.payload.fx_chain_node_id === anc.fxChainId
        );
        if (ownerCh) state.selectedChannelId = ownerCh.id;
      }
    } else if (node.kind === "phrase") {
      state.selectedPhraseId = node.id;
      if (state.selectedRealizationId) {
        const curR = getNode(state.selectedRealizationId);
        const curAnc = curR ? resolveRealizationAncestry(curR) : null;
        if (!curAnc || curAnc.phraseId !== node.id) {
          state.selectedRealizationId = null;
        }
      }
    } else if (node.kind === "voice") {
      state.selectedVoiceId = node.id;
      if (state.selectedRealizationId) {
        const curR = getNode(state.selectedRealizationId);
        const curAnc = curR ? resolveRealizationAncestry(curR) : null;
        if (curAnc?.voiceId && curAnc.voiceId !== node.id) {
          state.selectedRealizationId = null;
        }
      }
    } else if (node.kind === "track") {
      if (!opts.keepTrackSelection) {
        state.selectedTrackId = node.id;
        state.selectedLaneId = null;
      }
      if (!opts.keepClipRef) {
        state.selectedClipRef = null;
        state.selectedAutoRef = null;
      }
    } else if (node.kind === "mix_board") {
      state.selectedBoardId = node.id;
      state.selectedChannelId = node.id;
    } else if (node.kind === "mix_channel") {
      state.selectedChannelId = node.id;
      const parentBoard = nodesByKind("mix_board").find((b) => (b.payload.channel_ids || []).includes(node.id));
      if (parentBoard) state.selectedBoardId = parentBoard.id;
    } else if (node.kind === "fx_chain") {
      const ownerCh = [...nodesByKind("mix_channel"), ...nodesByKind("mix_board")].find(
        (c) => c.payload.fx_chain_node_id === node.id
      );
      if (ownerCh) {
        state.selectedChannelId = ownerCh.id;
        if (ownerCh.kind === "mix_board") state.selectedBoardId = ownerCh.id;
        else {
          const parentBoard = nodesByKind("mix_board").find((b) => (b.payload.channel_ids || []).includes(ownerCh.id));
          if (parentBoard) state.selectedBoardId = parentBoard.id;
        }
      }
    } else if (node.kind === "curve") {
      if (!opts.keepClipRef) {
        for (const tr of nodesByKind("track")) {
          const matchAuto = (tr.payload.automations || []).find((a) => a.curve_node_id === node.id);
          if (matchAuto) {
            state.selectedTrackId = tr.id;
            state.selectedAutoRef = { trackId: tr.id, autoId: matchAuto.auto_id };
            state.selectedClipRef = null;
            if (matchAuto.lane_id) state.selectedLaneId = matchAuto.lane_id;
            break;
          }
        }
      }
    } else if (node.kind === "text") {
      const ownerPhrase = nodesByKind("phrase").find((p) => p.payload.lyrics_node_id === node.id);
      if (ownerPhrase) state.selectedPhraseId = ownerPhrase.id;
      const ownerVoice = nodesByKind("voice").find((v) => v.payload.caption_node_id === node.id);
      if (ownerVoice) state.selectedVoiceId = ownerVoice.id;
    } else if (node.kind === "decimal") {
      const ownerReal = nodesByKind("realization").find((r) => (r.origin?.inputs?.seed || []).includes(node.id));
      if (ownerReal) {
        state.selectedRealizationId = ownerReal.id;
        const anc = resolveRealizationAncestry(ownerReal);
        if (anc.phraseId) state.selectedPhraseId = anc.phraseId;
        if (anc.voiceId) state.selectedVoiceId = anc.voiceId;
      }
      const ownerCh = [...nodesByKind("mix_channel"), ...nodesByKind("mix_board")].find(
        (c) => c.payload.gain_node_id === node.id || c.payload.pan_node_id === node.id
      );
      if (ownerCh) state.selectedChannelId = ownerCh.id;
    }

    persistSelectionState();
  }

  function getTagNode(tag) {
    const nid = state.data?.tags?.[tag];
    return nid ? getNode(nid) : null;
  }

  function midiName(pitch) {
    const names = ["C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B"];
    return `${names[pitch % 12]}${Math.floor(pitch / 12) - 1}`;
  }

  function isBlackKey(pitch) {
    return [1, 3, 6, 8, 10].includes(pitch % 12);
  }

  // ==================== WEBAUDIO MIXER & HORIZONTAL FX RACK ====================

  // ==================== UNIFIED LIVE TRACK × MIXER WEBAUDIO ENGINE ====================

  function normChannelKey(text) {
    return String(text || "")
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, "_")
      .replace(/^_+|_+$/g, "") || "master";
  }

  function flattenTrackForPlayback(trackNode, offsetBeat = 0, gainOffset = 0, channelOverride = "", visiting = new Set()) {
    if (!trackNode || visiting.has(trackNode.id)) return { clips: [], automations: [] };
    const nextVis = new Set(visiting);
    nextVis.add(trackNode.id);
    const clips = [];
    const innerAutos = [];

    for (const clip of trackNode.payload.clips || []) {
      const srcId = clip.source_node_id || clip.realization_id;
      const src = getNode(srcId);
      if (!src) continue;
      const absBeat = offsetBeat + Number(clip.start_beat || 0);
      const effGain = gainOffset + Number(clip.gain_db || 0);
      const clipCh = channelOverride || String(clip.channel || "").trim();

      if (src.kind === "track") {
        const sub = flattenTrackForPlayback(src, absBeat, effGain, clipCh, nextVis);
        clips.push(...sub.clips);
        innerAutos.push(...sub.automations);
      } else if (src.kind === "realization") {
        clips.push({
          realization_id: src.id,
          channel: normChannelKey(clipCh || trackNode.payload.name || "master"),
          start_beat: absBeat,
          gain_db: effGain,
          trim_start_sec: Number(clip.trim_start_sec || 0),
          trim_end_sec: clip.trim_end_sec != null ? Number(clip.trim_end_sec) : null,
        });
      }
    }

    const ownAutos = [];
    for (const auto of trackNode.payload.automations || []) {
      const cNode = getNode(auto.curve_node_id);
      if (!cNode || cNode.kind !== "curve") continue;
      ownAutos.push({
        channel: normChannelKey(channelOverride || auto.channel || "master"),
        param: String(auto.param || "gain_db").trim().toLowerCase(),
        start_beat: offsetBeat + Number(auto.start_beat || 0),
        duration_beats: Number(auto.duration_beats || 4),
        points: cNode.payload.points || [],
      });
    }
    return { clips, automations: [...innerAutos, ...ownAutos] };
  }

  function buildAutomationCurveArray(segments, totalSec, bpm, defaultValue, transformFn, stepsPerSec = 40) {
    const n = Math.max(2, Math.ceil(Math.max(0.1, totalSec) * stepsPerSec) + 1);
    const raw = new Float64Array(n);
    raw.fill(Number(defaultValue));
    const beatsPerSec = Math.max(30, Number(bpm || 120)) / 60;

    for (const seg of segments || []) {
      const sBeat = Number(seg.start_beat || 0);
      const dBeat = Number(seg.duration_beats || 0);
      if (!seg.points?.length || dBeat <= 0) continue;
      const pts = seg.points
        .map((p) => ({
          b: Number(p.beat ?? p.t ?? 0),
          v: Number(p.value ?? p.v ?? 0),
          interp: String(p.interp || "linear").toLowerCase(),
        }))
        .sort((a, b) => a.b - b.b);

      for (let i = 0; i < n; i++) {
        const beat = (i / (n - 1)) * totalSec * beatsPerSec;
        if (beat < sBeat || beat >= sBeat + dBeat) continue;
        const rel = beat - sBeat;
        let val = pts[0].v;
        if (rel >= pts[pts.length - 1].b) {
          val = pts[pts.length - 1].v;
        } else {
          for (let j = 0; j < pts.length - 1; j++) {
            const p0 = pts[j];
            const p1 = pts[j + 1];
            if (rel >= p0.b && rel <= p1.b) {
              if (p0.interp === "step" || p1.b <= p0.b + 1e-9) {
                val = p0.v;
              } else {
                const frac = (rel - p0.b) / (p1.b - p0.b);
                val = p0.v + frac * (p1.v - p0.v);
              }
              break;
            }
          }
        }
        raw[i] = val;
      }
    }

    const out = new Float32Array(n);
    for (let i = 0; i < n; i++) out[i] = transformFn(raw[i]);
    return out;
  }

  class WebAudioMixer {
    constructor() {
      this.ctx = null;
      this.playing = false;
      this.activeNodes = new Map(); // channelNodeId -> { input, hpf, low, mid, high, comp, dry, wet, conv, panner, autoPan, autoGain, gain, analyser, sends }
      this.activeSources = [];
      this.bufferCache = new Map(); // audio_url -> AudioBuffer
      this.masterInput = null;
      this.masterAutoPan = null;
      this.masterAutoGain = null;
      this.masterGain = null;
      this.masterAnalyser = null;
      this.meterRaf = null;
      this.stopTimer = null;
    }

    ensureContext() {
      if (!this.ctx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        this.ctx = new AudioCtx();
        this.masterInput = this.ctx.createGain();
        this.masterAutoPan = this.ctx.createStereoPanner();
        this.masterAutoGain = this.ctx.createGain();
        this.masterGain = this.ctx.createGain();
        this.masterAnalyser = this.ctx.createAnalyser();
        this.masterAnalyser.fftSize = 256;
        this.masterInput.connect(this.masterAutoPan);
        this.masterAutoPan.connect(this.masterAutoGain);
        this.masterAutoGain.connect(this.masterGain);
        this.masterGain.connect(this.masterAnalyser);
        this.masterAnalyser.connect(this.ctx.destination);
      }
      if (this.ctx.state === "suspended") this.ctx.resume();
    }

    async loadBuffer(audioUrl) {
      this.ensureContext();
      if (this.bufferCache.has(audioUrl)) return this.bufferCache.get(audioUrl);
      const resp = await fetch(audioUrl);
      const arr = await resp.arrayBuffer();
      const decoded = await this.ctx.decodeAudioData(arr);
      this.bufferCache.set(audioUrl, decoded);
      return decoded;
    }

    buildRoomImpulse(decaySec = 1.4) {
      const sr = this.ctx.sampleRate;
      const len = Math.max(1024, Math.floor(sr * Math.max(0.2, decaySec)));
      const buf = this.ctx.createBuffer(2, len, sr);
      for (let ch = 0; ch < 2; ch++) {
        const d = buf.getChannelData(ch);
        for (let i = 0; i < len; i++) {
          const env = Math.pow(1 - i / len, 2.6);
          d[i] = (Math.random() * 2 - 1) * env * 0.45;
        }
      }
      return buf;
    }

    dbToGain(db) {
      return Math.pow(10, Number(db || 0) / 20);
    }

    _collectBoardChannels(boardNode, out = [], seen = new Set()) {
      if (!boardNode || seen.has(boardNode.id)) return out;
      seen.add(boardNode.id);
      for (const cid of boardNode.payload.channel_ids || []) {
        const cn = getNode(cid);
        if (!cn) continue;
        if (cn.kind === "mix_channel") out.push(cn);
        else if (cn.kind === "mix_board") this._collectBoardChannels(cn, out, seen);
      }
      return out;
    }

    _buildStripChain(chKey, chNode) {
      const input = this.ctx.createGain();
      const hpf = this.ctx.createBiquadFilter();
      hpf.type = "highpass";
      hpf.frequency.value = 10;
      const low = this.ctx.createBiquadFilter();
      low.type = "lowshelf";
      low.frequency.value = 180;
      const mid = this.ctx.createBiquadFilter();
      mid.type = "peaking";
      mid.frequency.value = 1200;
      mid.Q.value = 1.0;
      const high = this.ctx.createBiquadFilter();
      high.type = "highshelf";
      high.frequency.value = 5500;
      const comp = this.ctx.createDynamicsCompressor();
      const dry = this.ctx.createGain();
      const wet = this.ctx.createGain();
      wet.gain.value = 0;
      const conv = this.ctx.createConvolver();
      conv.buffer = this.buildRoomImpulse(1.6);
      const panner = this.ctx.createStereoPanner();
      const autoPan = this.ctx.createStereoPanner();
      const autoGain = this.ctx.createGain();
      const gain = this.ctx.createGain();
      const analyser = this.ctx.createAnalyser();
      analyser.fftSize = 256;

      input.connect(hpf);
      hpf.connect(low);
      low.connect(mid);
      mid.connect(high);
      high.connect(comp);
      comp.connect(dry);
      comp.connect(conv);
      conv.connect(wet);
      dry.connect(panner);
      wet.connect(panner);
      panner.connect(autoPan);
      autoPan.connect(autoGain);
      autoGain.connect(gain);
      gain.connect(analyser);
      analyser.connect(this.masterInput);

      return { chKey, chNode, input, hpf, low, mid, high, comp, dry, wet, conv, panner, autoPan, autoGain, gain, analyser, sends: [] };
    }

    async playTrackAgainstMixer(trackNode, boardNode = null) {
      this.stop();
      if (!trackNode) {
        showToast("Select a Track first!");
        return;
      }
      this.ensureContext();
      const bpmNode = getTagNode("project.bpm");
      const bpm = bpmNode ? Math.max(30, Number(bpmNode.payload.value)) : 120;
      const secPerBeat = 60 / bpm;

      const { clips, automations } = flattenTrackForPlayback(trackNode);
      if (clips.length === 0) {
        showToast(`"${trackNode.name || trackNode.payload.name}" has no audio clips yet — glue a clip in 3 · Tracks!`);
        return;
      }

      // Decode all clips first
      const jobs = [];
      for (const clip of clips) {
        const rNode = getNode(clip.realization_id);
        if (!rNode || !rNode.audio_url) continue;
        try {
          const buf = await this.loadBuffer(rNode.audio_url);
          jobs.push({ clip, buf });
        } catch (err) {
          console.warn("Failed to decode clip", clip.realization_id, err);
        }
      }
      if (jobs.length === 0) {
        showToast("No playable audio buffers found on this track.");
        return;
      }

      // Build channel strips from active MixBoard (if selected), plus passthrough strips for unmapped channels
      const boardChannels = boardNode ? this._collectBoardChannels(boardNode) : [];
      const anySolo = boardChannels.some((c) => c.payload.solo);
      const chainByKey = new Map();
      const chainById = new Map();

      for (const ch of boardChannels) {
        const chKey = normChannelKey(ch.payload.channel_key || ch.payload.name);
        const chain = this._buildStripChain(chKey, ch);
        this.activeNodes.set(ch.id, chain);
        chainById.set(ch.id, chain);
        if (!chainByKey.has(chKey)) chainByKey.set(chKey, chain);
        this.applyChannelParams(ch, anySolo);
      }

      // Wire dynamic Sends between channels on the MixBoard (e.g. Piano -> Studio Room)
      for (const ch of boardChannels) {
        const srcChain = chainById.get(ch.id);
        if (!srcChain) continue;
        for (const s of ch.payload.sends || []) {
          const tgtChain = chainById.get(s.target_channel_id);
          if (!tgtChain || tgtChain === srcChain) continue;
          const lvlNode = s.level_node_id ? getNode(s.level_node_id) : null;
          const lvl = lvlNode ? Number(lvlNode.payload.value) : Number(s.level ?? 0);
          const sGain = this.ctx.createGain();
          sGain.gain.value = Math.max(0, lvl);
          (s.pre_fader ? srcChain.comp : srcChain.gain).connect(sGain);
          sGain.connect(tgtChain.input);
          srcChain.sends.push({ sendCfg: s, gainNode: sGain });
        }
      }

      // Ensure every routed clip channel has a strip (passthrough to Master at 0 dB if unmapped or Dry mode)
      for (const { clip } of jobs) {
        if (!chainByKey.has(clip.channel)) {
          const dryChain = this._buildStripChain(clip.channel, null);
          this.activeNodes.set(`__dry_${clip.channel}`, dryChain);
          chainByKey.set(clip.channel, dryChain);
        }
      }

      const startAt = this.ctx.currentTime + 0.05;
      let maxEndSec = 0;
      for (const { clip, buf } of jobs) {
        const chain = chainByKey.get(clip.channel);
        const src = this.ctx.createBufferSource();
        src.buffer = buf;
        const clipGain = this.ctx.createGain();
        clipGain.gain.value = this.dbToGain(clip.gain_db);
        src.connect(clipGain);
        clipGain.connect(chain.input);

        const offsetSec = Math.max(0, Number(clip.trim_start_sec || 0));
        const trimEnd = clip.trim_end_sec != null ? Number(clip.trim_end_sec) : buf.duration;
        const durSec = Math.max(0.05, Math.min(buf.duration - offsetSec, trimEnd - offsetSec));
        const when = startAt + Number(clip.start_beat || 0) * secPerBeat;
        src.start(when, offsetSec, durSec);
        this.activeSources.push(src);
        maxEndSec = Math.max(maxEndSec, Number(clip.start_beat || 0) * secPerBeat + durSec);
      }

      // Extend playback window slightly if reverb/automation extends past last clip
      const totalAutoSec = Math.max(maxEndSec, 0.25);

      // Group automation segments by `(channel, param)` and schedule LIVE WebAudio curves!
      const autoMap = new Map();
      for (const a of automations) {
        const k = `${a.channel}::${a.param}`;
        if (!autoMap.has(k)) autoMap.set(k, []);
        autoMap.get(k).push(a);
      }

      // Reset master automation params cleanly
      this.masterAutoGain.gain.cancelScheduledValues(startAt);
      this.masterAutoGain.gain.setValueAtTime(1.0, startAt);
      this.masterAutoPan.pan.cancelScheduledValues(startAt);
      this.masterAutoPan.pan.setValueAtTime(0.0, startAt);

      const mBaseGain = boardNode ? resolveChannelParam(boardNode, "gain_node_id", "gain_db", 0) : 0;
      this.masterGain.gain.setTargetAtTime(this.dbToGain(mBaseGain), this.ctx.currentTime, 0.01);

      const mGainSegs = autoMap.get("master::gain_db");
      if (mGainSegs?.length) {
        const curve = buildAutomationCurveArray(mGainSegs, totalAutoSec, bpm, mBaseGain, (db) => this.dbToGain(db - mBaseGain));
        this.masterAutoGain.gain.setValueCurveAtTime(curve, startAt, totalAutoSec);
      }
      const mPanSegs = autoMap.get("master::pan");
      if (mPanSegs?.length) {
        const curve = buildAutomationCurveArray(mPanSegs, totalAutoSec, bpm, 0, (pv) => Math.max(-1, Math.min(1, pv)));
        this.masterAutoPan.pan.setValueCurveAtTime(curve, startAt, totalAutoSec);
      }

      for (const [chKey, chain] of chainByKey.entries()) {
        const baseGain = chain.chNode ? resolveChannelParam(chain.chNode, "gain_node_id", "gain_db", 0) : 0;
        const basePan = chain.chNode ? resolveChannelParam(chain.chNode, "pan_node_id", "pan", 0) : 0;
        const gSegs = autoMap.get(`${chKey}::gain_db`);
        if (gSegs?.length) {
          const curve = buildAutomationCurveArray(gSegs, totalAutoSec, bpm, baseGain, (db) => this.dbToGain(db - baseGain));
          chain.autoGain.gain.setValueCurveAtTime(curve, startAt, totalAutoSec);
        }
        const pSegs = autoMap.get(`${chKey}::pan`);
        if (pSegs?.length) {
          const curve = buildAutomationCurveArray(pSegs, totalAutoSec, bpm, basePan, (pv) => Math.max(-1, Math.min(1, pv - basePan)));
          chain.autoPan.pan.setValueCurveAtTime(curve, startAt, totalAutoSec);
        }
      }

      this.playing = true;
      updateTrackPlayButton();

      const hasReverb = boardChannels.some((c) => resolveChannelFxModules(c).some((m) => m.type === "room" && m.enabled));
      const stopAfterSec = maxEndSec + (hasReverb ? 1.4 : 0.15);
      this.startMetersAndPlayhead(startAt, secPerBeat, stopAfterSec);
      this.stopTimer = setTimeout(() => this.stop(), Math.ceil((stopAfterSec + 0.08) * 1000));

      const autoTxt = automations.length ? ` + ${automations.length} live automation` : "";
      const mixTxt = boardNode ? ` × ${boardNode.name || boardNode.payload.name}` : " (Dry)";
      showToast(`▶ Playing ${trackNode.name || trackNode.payload.name}${mixTxt}${autoTxt}`);
    }

    async playAllChannels() {
      const tr = getNode(state.selectedTrackId) || nodesByKind("track")[0] || null;
      const bd = getNode(state.selectedBoardId) || getTagNode("project.master") || nodesByKind("mix_board")[0] || null;
      return this.playTrackAgainstMixer(tr, bd);
    }

    async playSingleUrl(audioUrl) {
      this.stop();
      try {
        const buf = await this.loadBuffer(audioUrl);
        const src = this.ctx.createBufferSource();
        src.buffer = buf;
        src.connect(this.ctx.destination);
        src.start();
        this.activeSources.push(src);
        this.playing = true;
        updateTrackPlayButton();
        this.stopTimer = setTimeout(() => this.stop(), Math.ceil((buf.duration + 0.1) * 1000));
      } catch (err) {
        showToast(`Playback error: ${err.message}`);
      }
    }

    applyChannelParams(ch, anySolo) {
      const chain = this.activeNodes.get(ch.id);
      if (!chain || !this.ctx) return;
      const p = ch.payload;
      const muted = p.mute || (anySolo && !p.solo);
      const gainDb = resolveChannelParam(ch, "gain_node_id", "gain_db", 0);
      const panVal = resolveChannelParam(ch, "pan_node_id", "pan", 0);
      chain.gain.gain.setTargetAtTime(muted ? 0 : this.dbToGain(gainDb), this.ctx.currentTime, 0.015);
      chain.panner.pan.setTargetAtTime(panVal, this.ctx.currentTime, 0.015);

      const fxByType = Object.fromEntries(resolveChannelFxModules(ch).map((f) => [f.type, f]));
      const hpfCfg = fxByType.hpf || { enabled: false, freq_hz: 20 };
      chain.hpf.frequency.setTargetAtTime(hpfCfg.enabled ? Number(hpfCfg.freq_hz || 80) : 10, this.ctx.currentTime, 0.015);

      const eqCfg = fxByType.eq3 || { enabled: false, low_db: 0, mid_db: 0, high_db: 0 };
      chain.low.gain.setTargetAtTime(eqCfg.enabled ? Number(eqCfg.low_db || 0) : 0, this.ctx.currentTime, 0.015);
      chain.mid.gain.setTargetAtTime(eqCfg.enabled ? Number(eqCfg.mid_db || 0) : 0, this.ctx.currentTime, 0.015);
      chain.high.gain.setTargetAtTime(eqCfg.enabled ? Number(eqCfg.high_db || 0) : 0, this.ctx.currentTime, 0.015);

      const compCfg = fxByType.comp || { enabled: false, threshold_db: -18, ratio: 3, attack_ms: 12, release_ms: 140 };
      chain.comp.threshold.setTargetAtTime(compCfg.enabled ? Number(compCfg.threshold_db ?? -18) : 0, this.ctx.currentTime, 0.015);
      chain.comp.ratio.setTargetAtTime(compCfg.enabled ? Number(compCfg.ratio ?? 3) : 1, this.ctx.currentTime, 0.015);
      chain.comp.attack.setTargetAtTime(Number(compCfg.attack_ms ?? 12) / 1000, this.ctx.currentTime, 0.015);
      chain.comp.release.setTargetAtTime(Number(compCfg.release_ms ?? 140) / 1000, this.ctx.currentTime, 0.015);

      const roomCfg = fxByType.room || { enabled: false, wet: 0.18 };
      const wetVal = roomCfg.enabled ? Math.max(0, Math.min(1, Number(roomCfg.wet ?? 0.18))) : 0;
      chain.dry.gain.setTargetAtTime(wetVal >= 0.99 ? 0 : (1 - wetVal * 0.4), this.ctx.currentTime, 0.015);
      chain.wet.gain.setTargetAtTime(wetVal, this.ctx.currentTime, 0.015);

      for (const sEntry of chain.sends || []) {
        const s = sEntry.sendCfg;
        const lvlNode = s.level_node_id ? getNode(s.level_node_id) : null;
        const lvl = lvlNode ? Number(lvlNode.payload.value) : Number(s.level ?? 0);
        sEntry.gainNode.gain.setTargetAtTime(Math.max(0, lvl), this.ctx.currentTime, 0.015);
      }
    }

    syncAllLiveParams() {
      if (!this.playing) return;
      const channels = nodesByKind("mix_channel");
      const anySolo = channels.some((c) => c.payload.solo);
      for (const ch of channels) this.applyChannelParams(ch, anySolo);
      const board = getNode(state.selectedBoardId) || getTagNode("project.master");
      if (board && this.masterGain && this.ctx) {
        const mGain = resolveChannelParam(board, "gain_node_id", "gain_db", 0);
        this.masterGain.gain.setTargetAtTime(this.dbToGain(mGain), this.ctx.currentTime, 0.015);
      }
    }

    startMetersAndPlayhead(startAt, secPerBeat, stopAfterSec) {
      cancelAnimationFrame(this.meterRaf);
      const buf = new Uint8Array(128);
      const tick = () => {
        if (!this.playing) return;
        const elapsed = this.ctx.currentTime - startAt;
        if (elapsed >= stopAfterSec) {
          this.stop();
          return;
        }
        state.tracksView.playheadBeat = Math.max(0, elapsed / secPerBeat);
        updateTracksPlayheadDom();

        for (const [chId, chain] of this.activeNodes.entries()) {
          if (chId.startsWith("__")) continue;
          chain.analyser.getByteTimeDomainData(buf);
          let peak = 0;
          for (let i = 0; i < buf.length; i++) peak = Math.max(peak, Math.abs((buf[i] - 128) / 128));
          const fill = document.querySelector(`[data-meter-id="${chId}"]`);
          if (fill) fill.style.height = `${Math.min(100, Math.round(peak * 140))}%`;
        }
        if (this.masterAnalyser) {
          this.masterAnalyser.getByteTimeDomainData(buf);
          let peak = 0;
          for (let i = 0; i < buf.length; i++) peak = Math.max(peak, Math.abs((buf[i] - 128) / 128));
          const fill = document.querySelector(`[data-meter-id="__master__"]`);
          if (fill) fill.style.height = `${Math.min(100, Math.round(peak * 140))}%`;
        }
        this.meterRaf = requestAnimationFrame(tick);
      };
      this.meterRaf = requestAnimationFrame(tick);
    }

    stop() {
      cancelAnimationFrame(this.meterRaf);
      clearTimeout(this.stopTimer);
      for (const s of this.activeSources) {
        try { s.stop(); } catch (_) {}
      }
      this.activeSources = [];
      for (const chain of this.activeNodes.values()) {
        try { chain.analyser.disconnect(); } catch (_) {}
      }
      this.activeNodes.clear();
      if (this.ctx && this.masterAutoGain && this.masterAutoPan) {
        const now = this.ctx.currentTime;
        this.masterAutoGain.gain.cancelScheduledValues(now);
        this.masterAutoGain.gain.setValueAtTime(1.0, now);
        this.masterAutoPan.pan.cancelScheduledValues(now);
        this.masterAutoPan.pan.setValueAtTime(0.0, now);
      }
      this.playing = false;
      state.tracksView.playheadBeat = null;
      updateTrackPlayButton();
      updateTracksPlayheadDom();
      document.querySelectorAll(".meter-fill").forEach((el) => { el.style.height = "0%"; });
    }
  }

  const audioMixer = new WebAudioMixer();
  const trackPlayer = audioMixer;

  // ==================== INSTANT COMPOSER MELODY PLAYER (SPACEBAR) ====================

  class PhraseSynthPlayer {
    constructor() {
      this.ctx = null;
      this.playing = false;
      this.activeOscs = [];
      this.rafId = null;
      this.stopTimer = null;
    }

    ensureContext() {
      if (!this.ctx) {
        const AudioCtx = window.AudioContext || window.webkitAudioContext;
        this.ctx = new AudioCtx();
      }
      if (this.ctx.state === "suspended") this.ctx.resume();
    }

    midiToHz(pitch) {
      return 440 * Math.pow(2, (Number(pitch) - 69) / 12);
    }

    scheduleNote(pitch, startAt, durSec, velocity = 96) {
      const freq = this.midiToHz(pitch);
      const gainLevel = Math.max(0.05, Math.min(1, Number(velocity) / 127)) * 0.22;
      const env = this.ctx.createGain();
      const filter = this.ctx.createBiquadFilter();
      filter.type = "lowpass";
      filter.frequency.setValueAtTime(Math.min(6000, freq * 5.5), startAt);

      const atk = Math.min(0.018, durSec * 0.2);
      const rel = Math.min(0.09, durSec * 0.35);
      const endAt = startAt + Math.max(0.05, durSec);

      env.gain.setValueAtTime(0.0001, startAt);
      env.gain.linearRampToValueAtTime(gainLevel, startAt + atk);
      env.gain.setValueAtTime(gainLevel * 0.85, Math.max(startAt + atk, endAt - rel));
      env.gain.exponentialRampToValueAtTime(0.0001, endAt + 0.04);

      filter.connect(env);
      env.connect(this.ctx.destination);

      const harmonics = [
        [1, 1.0],
        [2, 0.38],
        [3, 0.16],
      ];
      for (const [mult, weight] of harmonics) {
        const osc = this.ctx.createOscillator();
        const hGain = this.ctx.createGain();
        osc.type = mult === 1 ? "triangle" : "sine";
        osc.frequency.setValueAtTime(freq * mult, startAt);
        hGain.gain.setValueAtTime(weight * 0.65, startAt);
        osc.connect(hGain);
        hGain.connect(filter);
        osc.start(startAt);
        osc.stop(endAt + 0.06);
        this.activeOscs.push(osc);
      }
    }

    previewNote(pitch, durSec = 0.2) {
      try {
        this.ensureContext();
        this.scheduleNote(pitch, this.ctx.currentTime + 0.005, durSec, 92);
      } catch (_) {}
    }

    playPhrase(phrase, bpm) {
      this.stop();
      if (!phrase) return;
      const notes = phrase.payload.notes || [];
      if (notes.length === 0) {
        showToast("Phrase has no notes yet — click on the piano roll to add notes!");
        return;
      }
      this.ensureContext();
      const safeBpm = Math.max(30, Number(bpm || 120));
      const secPerBeat = 60 / safeBpm;
      const startAt = this.ctx.currentTime + 0.03;

      let maxBeat = Math.max(4, Number(phrase.payload.length_bars || 4) * 4);
      for (const n of notes) {
        const sb = Number(n.start_beat);
        const db = Math.max(0.1, Number(n.dur_beats));
        maxBeat = Math.max(maxBeat, sb + db);
        this.scheduleNote(n.pitch, startAt + sb * secPerBeat, db * secPerBeat, n.velocity ?? 96);
      }

      this.playing = true;
      updateMelodyPlayButton();

      const totalSec = maxBeat * secPerBeat;
      const tick = () => {
        if (!this.playing) return;
        const elapsed = this.ctx.currentTime - startAt;
        if (elapsed >= totalSec) {
          this.stop();
          return;
        }
        state.pianoRoll.playheadBeat = Math.max(0, elapsed / secPerBeat);
        drawPianoRoll();
        this.rafId = requestAnimationFrame(tick);
      };
      this.rafId = requestAnimationFrame(tick);
      this.stopTimer = setTimeout(() => this.stop(), Math.ceil((totalSec + 0.15) * 1000));
    }

    stop() {
      cancelAnimationFrame(this.rafId);
      clearTimeout(this.stopTimer);
      for (const osc of this.activeOscs) {
        try { osc.stop(); } catch (_) {}
      }
      this.activeOscs = [];
      this.playing = false;
      state.pianoRoll.playheadBeat = null;
      updateMelodyPlayButton();
      drawPianoRoll();
    }
  }

  const melodyPlayer = new PhraseSynthPlayer();

  function updateTrackPlayButton() {
    const btn = document.getElementById("btnPlaySelectedTrack");
    if (btn) btn.textContent = audioMixer.playing ? "■ Stop (Space)" : "▶ Play (Space)";
    const mixBtn = document.getElementById("btnPlayMix");
    if (mixBtn) mixBtn.textContent = audioMixer.playing ? "■ Playing…" : "▶ Play Mix";
  }

  function updateTracksPlayheadDom() {
    const el = document.getElementById("tracksPlayheadLine");
    if (!el) return;
    const pb = state.tracksView.playheadBeat;
    if (pb === null) {
      el.classList.add("hidden");
      return;
    }
    el.classList.remove("hidden");
    el.style.left = `${state.tracksView.headerWidth + pb * state.tracksView.beatWidth}px`;
  }

  function updateMelodyPlayButton() {
    const btn = document.getElementById("btnPlayMelody");
    if (!btn) return;
    btn.textContent = melodyPlayer.playing ? "■ Stop Melody (Space)" : "▶ Play Melody (Space)";
  }

  function toggleComposerMelody() {
    if (melodyPlayer.playing) {
      melodyPlayer.stop();
      return;
    }
    const phrase = getNode(state.selectedPhraseId);
    const bpmNode = getTagNode("project.bpm");
    const bpm = bpmNode ? Number(bpmNode.payload.value) : 120;
    melodyPlayer.playPhrase(phrase, bpm);
  }

  // ==================== STATE SYNC & TOPBAR ====================

  function applyServerState(newState, opts = {}) {
    state.data = newState;
    if (!state.selectionRestored) {
      state.selectionRestored = true;
      restoreSelectionState(newState);
    }
    const phrases = nodesByKind("phrase");
    const voices = nodesByKind("voice");
    const tracks = nodesByKind("track");
    const boards = nodesByKind("mix_board");
    const channels = nodesByKind("mix_channel");

    if (!state.selectedPhraseId || !getNode(state.selectedPhraseId)) {
      state.selectedPhraseId = phrases[0]?.id || null;
    }
    if (!state.selectedVoiceId || !getNode(state.selectedVoiceId)) {
      state.selectedVoiceId = voices[0]?.id || null;
    }
    if (state.selectedRealizationId && !getNode(state.selectedRealizationId)) {
      state.selectedRealizationId = null;
    }
    if (!state.selectedTrackId || !getNode(state.selectedTrackId)) {
      const activeTr = tracks.find((t) => t.metadata?.active) || tracks[0];
      state.selectedTrackId = activeTr?.id || null;
    }
    if (!state.selectedBoardId || !getNode(state.selectedBoardId)) {
      const masterBoard = getTagNode("project.master");
      state.selectedBoardId = (masterBoard?.kind === "mix_board" ? masterBoard.id : null) || boards[0]?.id || null;
    }
    if (!state.selectedChannelId || !getNode(state.selectedChannelId)) {
      state.selectedChannelId = channels[0]?.id || state.selectedBoardId || null;
    }
    if (state.selectedNodeId && !getNode(state.selectedNodeId)) {
      state.selectedNodeId = null;
    }
    if (!state.selectedNodeId) {
      state.selectedNodeId = state.selectedRealizationId || state.selectedPhraseId || state.selectedTrackId || null;
    }
    if (state.selectedClipRef) {
      const tr = getNode(state.selectedClipRef.trackId);
      const exists = tr && (tr.payload.clips || []).some((c) => c.clip_id === state.selectedClipRef.clipId);
      if (!exists) state.selectedClipRef = null;
    }
    if (state.selectedAutoRef) {
      const tr = getNode(state.selectedAutoRef.trackId);
      const exists = tr && (tr.payload.automations || []).some((a) => a.auto_id === state.selectedAutoRef.autoId);
      if (!exists) state.selectedAutoRef = null;
    }
    persistSelectionState();
    renderAll(opts);
    audioMixer.syncAllLiveParams();
  }

  async function refreshState() {
    const s = await api("GET", "/api/state");
    applyServerState(s);
    setSaveStatus(`Saved · ${s.nodes.length} nodes`, true);
  }

  function renderTopbar() {
    const bpmNode = getTagNode("project.bpm");
    const bpmInput = document.getElementById("tagBpmInput");
    if (bpmNode && document.activeElement !== bpmInput) {
      bpmInput.value = bpmNode.payload.value;
      bpmInput.disabled = bpmNode.is_immutable;
    }
    const keyNode = getTagNode("project.key");
    document.getElementById("tagKeyValue").textContent = keyNode ? keyNode.payload.value : "—";
    document.getElementById("btnUndo").disabled = !state.data.can_undo;
    document.getElementById("btnRedo").disabled = !state.data.can_redo;
  }

  // ==================== LENS 1: COMPOSER & LYRICS ====================

  function resolveVoiceCaptionText(voice) {
    if (!voice) return "";
    const nid = voice.payload?.caption_node_id;
    if (nid) {
      const capNode = getNode(nid);
      if (capNode && capNode.kind === "text") return capNode.payload.value || "";
    }
    return voice.payload?.caption || "";
  }

  function resolvePhraseLyricsText(phrase) {
    if (!phrase) return "";
    const nid = phrase.payload?.lyrics_node_id;
    if (nid) {
      const lyrNode = getNode(nid);
      if (lyrNode && lyrNode.kind === "text") return lyrNode.payload.value || "";
    }
    return phrase.payload?.lyrics_text || "";
  }

  function renderComposerControls() {
    const phraseSel = document.getElementById("composerPhraseSelect");
    const phrases = nodesByKind("phrase");
    phraseSel.innerHTML = phrases.length
      ? phrases
          .map((p) => `<option value="${p.id}" ${p.id === state.selectedPhraseId ? "selected" : ""}>${phraseDisplayName(p)}${p.is_derived ? " 🔒" : ""}</option>`)
          .join("")
      : `<option value="">(No phrases)</option>`;
    phraseSel.disabled = phrases.length === 0;

    const voiceSel = document.getElementById("composerVoiceSelect");
    const voices = nodesByKind("voice");
    voiceSel.innerHTML = voices
      .map((v) => `<option value="${v.id}" ${v.id === state.selectedVoiceId ? "selected" : ""}>${voiceDisplayName(v)} (${v.payload.role})</option>`)
      .join("");

    const phrase = getNode(state.selectedPhraseId);
    const nameInput = document.getElementById("composerPhraseNameInput");
    const delBtn = document.getElementById("btnDeletePhrase");
    const detectBtn = document.getElementById("btnDetectKey");
    const playBtn = document.getElementById("btnPlayMelody");
    const guideBtn = document.getElementById("btnPreviewGuide");
    const aceBtn = document.getElementById("btnRenderAceStep");
    const immBanner = document.getElementById("composerImmutableBanner");
    const lyrEl = document.getElementById("composerLyrics");

    if (nameInput && document.activeElement !== nameInput) {
      nameInput.value = phrase ? phraseDisplayName(phrase) : "";
      nameInput.disabled = !phrase;
    }
    if (delBtn) delBtn.disabled = !phrase;
    if (detectBtn) detectBtn.disabled = !phrase;
    if (playBtn) playBtn.disabled = !phrase;
    if (guideBtn) guideBtn.disabled = !phrase;
    if (aceBtn) {
      aceBtn.disabled = !phrase;
      const primEng = primaryEngineForVoice(voice);
      aceBtn.textContent = `✦ Render ${engineDisplayLabel(primEng)}`;
    }

    if (phrase) {
      immBanner.classList.toggle("hidden", !phrase.is_immutable);
      const lyrNode = phrase.payload.lyrics_node_id ? getNode(phrase.payload.lyrics_node_id) : null;
      const lyrText = resolvePhraseLyricsText(phrase);
      lyrEl.disabled = phrase.is_immutable || (lyrNode ? lyrNode.is_immutable : false);
      if (document.activeElement !== lyrEl) {
        lyrEl.value = lyrText;
      }
      const lyrBadge = document.getElementById("lyricsScopeBadge");
      if (lyrBadge) {
        if (lyrNode && lyrNode.is_named) {
          lyrBadge.textContent = `🏷 ${lyrNode.name}`;
          lyrBadge.className = "badge badge-ok";
        } else {
          lyrBadge.textContent = "Private";
          lyrBadge.className = "badge badge-muted";
        }
      }
      const lyrPicker = document.getElementById("lyricsSharedPicker");
      if (lyrPicker) {
        const namedTexts = namedNodesByKind("text").filter((t) => (t.payload.role || "") !== "key");
        lyrPicker.innerHTML = `<option value="">Shared lyrics…</option>` +
          namedTexts.map((t) => `<option value="${t.id}" ${t.id === phrase.payload.lyrics_node_id ? "selected" : ""}>🏷 ${t.name}</option>`).join("");
      }
      const barsInput = document.getElementById("prBarsInput");
      if (barsInput && document.activeElement !== barsInput) {
        barsInput.value = phrase.payload.length_bars;
        barsInput.disabled = phrase.is_immutable;
      }
      document.getElementById("phraseMetaInfo").textContent =
        `${phrase.payload.notes.length} notes · ${phrase.id}`;
      updateFinnishAlignment(phrase);
    } else {
      immBanner.classList.add("hidden");
      lyrEl.disabled = true;
      if (document.activeElement !== lyrEl) lyrEl.value = "";
      document.getElementById("phraseMetaInfo").textContent = "No phrase — click + Phrase";
      document.getElementById("alignBadge").textContent = "–";
      document.getElementById("alignBadge").className = "badge";
      document.getElementById("sylCount").textContent = "0";
      document.getElementById("noteCount").textContent = "0";
      document.getElementById("syllableChips").innerHTML = "";
      document.getElementById("ipaPreview").textContent = "—";
      document.getElementById("alignWarnings").classList.add("hidden");
    }

    const voice = getNode(state.selectedVoiceId);
    const vBox = document.getElementById("activeVoiceSummary");
    if (voice) {
      vBox.innerHTML = `<strong>${voiceDisplayName(voice)}</strong> <span class="badge">${voice.payload.role}</span><br/>
        <span class="muted">Config:</span> <code>${voice.payload.engine_id} · ${voice.payload.model_ref || "auto"}</code><br/>
        <span class="muted">${resolveVoiceCaptionText(voice)}</span>`;
    }
    drawPianoRoll();
    renderLatestRealizationBar();
    renderPhraseRendersDrawer();
  }

  let alignReqCounter = 0;
  async function updateFinnishAlignment(phrase) {
    const token = ++alignReqCounter;
    try {
      const lyrText = resolvePhraseLyricsText(phrase);
      const rep = await api("POST", "/api/analyze/finnish", {
        lyrics_text: lyrText,
        notes: phrase.payload.notes || [],
      });
      if (token !== alignReqCounter) return;
      state.lastAlignment = rep;

      const badge = document.getElementById("alignBadge");
      const statusMap = {
        exact: ["EXACT 1:1", "badge badge-ok"],
        melisma_ok: ["MELISMA OK", "badge badge-ok"],
        overflow_warning: ["OVERFLOW!", "badge badge-err"],
        empty: ["NO LYRICS", "badge badge-muted"],
      };
      const [label, cls] = statusMap[rep.status] || [rep.status, "badge"];
      badge.textContent = label;
      badge.className = cls;

      document.getElementById("sylCount").textContent = rep.syllable_count;
      document.getElementById("noteCount").textContent = rep.note_count;
      document.getElementById("ipaPreview").textContent = rep.ipa || "—";

      const chips = document.getElementById("syllableChips");
      const noteCap = rep.note_count;
      chips.innerHTML = (rep.syllables || [])
        .map((s, i) => `<span class="syl-chip ${i >= noteCap && noteCap > 0 ? "overflow" : ""}">${s}</span>`)
        .join("");

      const warnEl = document.getElementById("alignWarnings");
      if (rep.warnings && rep.warnings.length && resolvePhraseLyricsText(phrase).trim()) {
        warnEl.textContent = rep.warnings.join(" ");
        warnEl.classList.remove("hidden");
      } else {
        warnEl.classList.add("hidden");
      }
      drawPianoRoll();
    } catch (_) {}
  }

  function staleBadgeHtml(nodeId, text = "↻ STALE", cls = "badge-err") {
    const busy = state.refreshingNodeIds.has(nodeId);
    const label = busy ? "⏳ Refreshing…" : text;
    return `<button type="button" class="badge ${cls} badge-clickable" data-refresh-stale="${nodeId}" ${busy ? "disabled" : ""} title="Click to refresh ${nodeId} in-place (recomputes stale upstream too)">${label}</button>`;
  }

  async function refreshStaleNodeById(nodeId, triggerBtn = null) {
    if (!nodeId || state.refreshingNodeIds.has(nodeId)) return;
    await flushAllPendingSaves();
    state.refreshingNodeIds.add(nodeId);
    if (triggerBtn) {
      triggerBtn.disabled = true;
      triggerBtn.textContent = "⏳ Refreshing…";
    }
    const targetNode = getNode(nodeId);
    showToast(`↻ Refreshing ${targetNode?.label || nodeId} in-place…`, 6000);
    try {
      const res = await api("POST", `/api/nodes/${encodeURIComponent(nodeId)}/recompute`, {});
      // If we just refreshed the latest arrangement render, keep its audio player pointed at the fresh WAV
      if (state.lastArrangementRender && state.lastArrangementRender.nodeId === nodeId && res.node?.audio_url) {
        state.lastArrangementRender.audioUrl = res.node.audio_url;
      }
      state.refreshingNodeIds.delete(nodeId);
      applyServerState(res.state);
      const nRef = res.refreshed_ids?.length || 0;
      const warnTxt = res.warnings?.length ? ` · ⚠ ${res.warnings[0]}` : "";
      showToast(
        nRef ? `Refreshed ${res.node?.label || nodeId} in-place (${nRef} node${nRef > 1 ? "s" : ""})${warnTxt}` : `${nodeId} is already fresh`,
        4000
      );
    } catch (err) {
      state.refreshingNodeIds.delete(nodeId);
      showToast(`Refresh failed: ${err.message}`, 5500);
      renderAll();
    }
  }

  function getPhraseRealizations(phraseId) {
    if (!phraseId) return [];
    return nodesByKind("realization").filter(
      (r) => r.origin?.type === "derivation" && (r.origin.inputs?.phrase || []).includes(phraseId)
    );
  }

  function getActivePhraseRealization(phraseId) {
    const phraseReals = getPhraseRealizations(phraseId);
    if (!phraseReals.length) return null;
    if (state.selectedRealizationId) {
      const explicit = phraseReals.find((r) => r.id === state.selectedRealizationId);
      if (explicit) return explicit;
    }
    const sameVoiceReals = phraseReals.filter(
      (r) => (r.origin.inputs?.voice || []).includes(state.selectedVoiceId)
    );
    const pool = sameVoiceReals.length ? sameVoiceReals : phraseReals;
    return pool[pool.length - 1];
  }

  function renderLatestRealizationBar() {
    const bar = document.getElementById("renderResultBar");
    const latest = getActivePhraseRealization(state.selectedPhraseId);
    if (!latest) {
      bar.innerHTML = `<span class="muted">No realization for this phrase yet — click <strong>Preview Guide</strong> or <strong>Render ACE-Step</strong>.</span>`;
      return;
    }
    const m = latest.payload.metrics || {};
    const staleTag = latest.is_stale
      ? staleBadgeHtml(latest.id, "↻ STALE (Click to Refresh)")
      : `<span class="badge badge-ok">FRESH</span>`;
    const metricsTxt = m.oct_fold !== undefined
      ? `pitch ${Math.round((m.within_1_semitone || 0) * 100)}% · oct_fold ${Math.round(m.oct_fold * 100)}% · chroma ${Math.round((m.chroma_cosine || 0) * 100)}%`
      : `${latest.payload.duration_sec}s`;
    const takeSeedId = latest.origin?.inputs?.seed?.[0] || null;
    const takeSeedNode = takeSeedId ? getNode(takeSeedId) : null;
    const takeSeedVal = takeSeedNode ? takeSeedNode.payload.value : (latest.origin?.params?.seed ?? 42);
    const seedIsShared = takeSeedNode && (takeSeedNode.downstream || []).length > 1;
    const seedCtrlHtml = takeSeedNode && takeSeedNode.is_editable && !seedIsShared
      ? `<label class="muted" style="display:inline-flex;align-items:center;gap:4px" title="Private seed for ONLY this take — edit &amp; click ↻ STALE to reroll in-place">
           Seed <input type="number" id="takeSeedInput" value="${takeSeedVal}" style="width:64px" />
         </label>
         <button class="btn btn-sm" id="btnTakeRollSeed" title="Reroll this take's private seed only">🎲</button>
         <button class="icon-btn ${takeSeedNode.is_named ? "named" : ""}" id="btnTakeNameSeed" title="Name &amp; share this take's seed">🏷</button>`
      : `<span class="badge badge-muted" title="Seed used for this take">seed ${takeSeedVal}</span>`;
    const isGloballySelected = state.selectedNodeId === latest.id;
    bar.innerHTML = `
      ${staleTag}
      <strong id="activeRealTitle" style="cursor:pointer" title="Click to select this realization across all views">${nodeDisplayName(latest)}</strong>
      ${isGloballySelected ? `<span class="badge badge-tag" title="Selected across all views">● Selected</span>` : ""}
      ${seedCtrlHtml}
      <span class="muted">${m.engine_id || ""} · ${m.model_ref || ""} · ${metricsTxt}</span>
      ${latest.audio_url ? `<audio controls src="${latest.audio_url}"></audio>` : ""}
    `;
    document.getElementById("activeRealTitle")?.addEventListener("click", () => {
      selectEntity(latest.id);
      renderComposerControls();
      showToast(`Selected ${nodeDisplayName(latest)} across all views`);
    });
    if (takeSeedNode && takeSeedNode.is_editable && !seedIsShared) {
      document.getElementById("takeSeedInput")?.addEventListener("change", (e) => {
        const p = structuredClone(takeSeedNode.payload);
        p.value = String(Math.round(Number(e.target.value || 42)));
        scheduleNodeSave(takeSeedNode.id, p, 80);
      });
      document.getElementById("btnTakeRollSeed")?.addEventListener("click", () => {
        const nextSeed = Math.floor(1 + Math.random() * 99999);
        const inp = document.getElementById("takeSeedInput");
        if (inp) inp.value = String(nextSeed);
        const p = structuredClone(takeSeedNode.payload);
        p.value = String(nextSeed);
        scheduleNodeSave(takeSeedNode.id, p, 60);
        showToast(`Take seed set to ${nextSeed} — click ↻ STALE to reroll ONLY this clip!`);
      });
      document.getElementById("btnTakeNameSeed")?.addEventListener("click", () => {
        promptRenameNode(takeSeedNode.id, "Mikä tämä Seed-solmu on?");
      });
    }
  }

  function renderPhraseRendersDrawer() {
    const toggleBar = document.getElementById("phraseRendersToggleBar");
    const chevron = document.getElementById("phraseRendersChevron");
    const titleEl = document.getElementById("phraseRendersTitle");
    const countEl = document.getElementById("phraseRendersCount");
    const staleEl = document.getElementById("phraseRendersStaleBadge");
    const summaryEl = document.getElementById("phraseRendersSummary");
    const bodyEl = document.getElementById("phraseRendersBody");
    if (!toggleBar || !bodyEl) return;

    const phrase = getNode(state.selectedPhraseId);
    const reals = getPhraseRealizations(state.selectedPhraseId);
    const activeReal = getActivePhraseRealization(state.selectedPhraseId);
    const staleCount = reals.filter((r) => r.is_stale).length;

    titleEl.textContent = phrase ? `Renders — ${phraseDisplayName(phrase)}` : "Phrase Renders";
    countEl.textContent = String(reals.length);
    countEl.className = reals.length > 0 ? "badge badge-derived" : "badge badge-muted";
    if (staleCount > 0) {
      staleEl.textContent = `${staleCount} stale`;
      staleEl.classList.remove("hidden");
    } else {
      staleEl.classList.add("hidden");
    }

    const open = Boolean(state.phraseRendersOpen);
    chevron.textContent = open ? "▾" : "▸";
    toggleBar.setAttribute("aria-expanded", open ? "true" : "false");
    bodyEl.classList.toggle("hidden", !open);

    if (reals.length === 0) {
      summaryEl.textContent = "No renders yet for this phrase";
    } else if (activeReal) {
      summaryEl.textContent = `Selected: ${nodeDisplayName(activeReal)} · click to ${open ? "hide" : "show"} all`;
    } else {
      summaryEl.textContent = `Click to ${open ? "hide" : "show"} ${reals.length} render(s)`;
    }

    if (!open) {
      bodyEl.innerHTML = "";
      return;
    }

    if (reals.length === 0) {
      bodyEl.innerHTML = `<span class="muted">No realizations rendered for this phrase yet. Click <strong>⚡ Preview Guide</strong> or <strong>✦ Render ACE-Step</strong> above.</span>`;
      return;
    }

    bodyEl.innerHTML = "";
    const ordered = [...reals].reverse();
    for (const r of ordered) {
      const m = r.payload.metrics || {};
      const voiceId = r.origin?.inputs?.voice?.[0] || null;
      const vNode = voiceId ? getNode(voiceId) : null;
      const seedId = r.origin?.inputs?.seed?.[0] || null;
      const sNode = seedId ? getNode(seedId) : null;
      const seedVal = sNode ? sNode.payload.value : (r.origin?.params?.seed ?? "—");
      const isSelected = r.id === state.selectedRealizationId || r.id === state.selectedNodeId || (!state.selectedRealizationId && activeReal?.id === r.id);
      const metricsTxt = m.oct_fold !== undefined
        ? `${r.payload.duration_sec}s · pitch ${Math.round((m.within_1_semitone || 0) * 100)}% · oct ${Math.round(m.oct_fold * 100)}%`
        : `${r.payload.duration_sec}s`;

      const row = document.createElement("div");
      row.className = `phrase-render-row ${isSelected ? "selected" : ""}`;
      row.dataset.realizationId = r.id;
      row.innerHTML = `
        <div class="phrase-render-info">
          ${r.is_stale ? staleBadgeHtml(r.id, "↻ STALE") : `<span class="badge badge-ok">FRESH</span>`}
          ${r.is_in_use ? `<span class="badge badge-tag">● IN USE</span>` : ""}
          <strong>${nodeDisplayName(r)}</strong>
          <code class="muted">${r.id}</code>
          ${vNode ? `<span class="badge">${voiceDisplayName(vNode)}</span>` : ""}
          <span class="muted">${m.engine_id || r.origin?.command || ""}${m.model_ref ? ` · ${m.model_ref}` : ""} · seed ${seedVal} · ${metricsTxt}</span>
        </div>
        <div class="phrase-render-actions">
          ${r.audio_url ? `<button type="button" class="btn btn-sm" data-act="play" title="Play this realization">▶</button>` : ""}
          <button type="button" class="btn btn-sm" data-act="rename" title="Name / share this realization">🏷</button>
          <button type="button" class="btn btn-sm btn-danger" data-act="delete" title="Delete this realization (Ctrl+Z undoable)">🗑</button>
        </div>
      `;
      row.addEventListener("click", (e) => {
        if (e.target.closest("button")) return;
        selectEntity(r.id);
        renderComposerControls();
      });
      row.querySelector('[data-act="play"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        selectEntity(r.id);
        renderComposerControls();
        if (r.audio_url) audioMixer.playSingleUrl(r.audio_url);
      });
      row.querySelector('[data-act="rename"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        promptRenameNode(r.id, "Mikä tämä renderöinti on?");
      });
      row.querySelector('[data-act="delete"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        deleteSelectedGraphNode(r);
      });
      bodyEl.appendChild(row);
    }
  }

  function scalePitchClassesFromKey(keyStr) {
    if (!keyStr) return null;
    const m = String(keyStr).trim().match(/^([A-G][#b]?)\s*(major|minor|maj|min|m)?/i);
    if (!m) return null;
    const rootMap = { C: 0, "C#": 1, Db: 1, D: 2, "D#": 3, Eb: 3, E: 4, F: 5, "F#": 6, Gb: 6, G: 7, "G#": 8, Ab: 8, A: 9, "A#": 10, Bb: 10, B: 11 };
    const root = rootMap[m[1]];
    if (root === undefined) return null;
    const isMinor = m[2] && m[2].toLowerCase().startsWith("min") || m[2] === "m";
    const intervals = isMinor ? [0, 2, 3, 5, 7, 8, 10] : [0, 2, 4, 5, 7, 9, 11];
    return new Set(intervals.map((iv) => (root + iv) % 12));
  }

  function drawPianoRoll() {
    const canvas = document.getElementById("pianoRollCanvas");
    if (!canvas) return;
    const phrase = getNode(state.selectedPhraseId);
    const pr = state.pianoRoll;
    const bars = Math.max(1, Number(phrase?.payload?.length_bars || 4));
    const totalBeats = bars * 4;
    const rows = pr.maxPitch - pr.minPitch + 1;
    const keyNode = getTagNode("project.key");
    const scalePcs = scalePitchClassesFromKey(keyNode?.payload?.value);

    canvas.width = pr.keyWidth + totalBeats * pr.beatWidth + 16;
    canvas.height = rows * pr.rowHeight + 24;
    const ctx = canvas.getContext("2d");
    ctx.clearRect(0, 0, canvas.width, canvas.height);

    // Draw rows & crisp white/black piano keys with subtle in-key scale highlighting
    for (let p = pr.maxPitch; p >= pr.minPitch; p--) {
      const row = pr.maxPitch - p;
      const y = 24 + row * pr.rowHeight;
      const inScale = scalePcs ? scalePcs.has(p % 12) : !isBlackKey(p);
      ctx.fillStyle = inScale ? "#151d2e" : "#0b0f18";
      ctx.fillRect(pr.keyWidth, y, canvas.width - pr.keyWidth, pr.rowHeight);

      ctx.fillStyle = isBlackKey(p) ? "#1e293b" : "#cbd5e1";
      ctx.fillRect(0, y, pr.keyWidth - 1, pr.rowHeight - 1);
      ctx.fillStyle = isBlackKey(p) ? "#94a3b8" : (p % 12 === 0 ? "#020617" : "#334155");
      ctx.font = `${p % 12 === 0 ? "700" : "500"} 10px ui-monospace, monospace`;
      if (p % 12 === 0 || !isBlackKey(p) || (scalePcs && inScale)) {
        ctx.fillText(midiName(p), 4, y + 11);
      }
      ctx.strokeStyle = p % 12 === 0 ? "#2c3b59" : "#1a2234";
      ctx.beginPath();
      ctx.moveTo(pr.keyWidth, y);
      ctx.lineTo(canvas.width, y);
      ctx.stroke();
    }

    // Draw bar, beat, and snap sub-beat vertical lines
    const subStep = Math.max(0.25, pr.snapBeats || 0.5);
    for (let b = 0; b <= totalBeats; b += subStep) {
      const x = pr.keyWidth + b * pr.beatWidth;
      const isBar = Math.abs(b % 4) < 1e-6;
      const isBeat = Math.abs(b % 1) < 1e-6;
      ctx.strokeStyle = isBar ? "#3b4a6b" : (isBeat ? "#222d44" : "#151c2c");
      ctx.beginPath();
      ctx.moveTo(x, isBar ? 0 : 24);
      ctx.lineTo(x, canvas.height);
      ctx.stroke();
      if (isBar && b < totalBeats) {
        ctx.fillStyle = "#8c9ab8";
        ctx.font = "600 11px Inter, sans-serif";
        ctx.fillText(`Bar ${Math.round(b / 4) + 1}`, x + 4, 15);
      }
    }

    if (!phrase) return;
    const notes = phrase.payload.notes || [];
    const alignedPairs = state.lastAlignment?.pairs || [];
    notes.forEach((n, idx) => {
      const p = Number(n.pitch);
      if (p < pr.minPitch || p > pr.maxPitch) return;
      const x = pr.keyWidth + Number(n.start_beat) * pr.beatWidth;
      const w = Math.max(12, Number(n.dur_beats) * pr.beatWidth - 2);
      const y = 24 + (pr.maxPitch - p) * pr.rowHeight + 1;
      const h = pr.rowHeight - 2;

      ctx.fillStyle = idx === pr.selectedNoteIdx ? "#22d3ee" : (phrase.is_immutable ? "#6366f1" : "#10b981");
      ctx.fillRect(x, y, w, h);
      ctx.strokeStyle = "#ecfdf5";
      ctx.lineWidth = idx === pr.selectedNoteIdx ? 1.5 : 0.6;
      ctx.strokeRect(x, y, w, h);

      const syl = n.syllable || alignedPairs[idx]?.syllable || "";
      const lbl = syl || (w >= 26 ? midiName(p) : "");
      if (lbl) {
        ctx.fillStyle = "#06111c";
        ctx.font = "bold 10px Inter, sans-serif";
        ctx.fillText(lbl, x + 4, y + 11);
      }
    });

    // Draw live Spacebar melody playhead
    if (pr.playheadBeat !== null && pr.playheadBeat >= 0) {
      const px = pr.keyWidth + pr.playheadBeat * pr.beatWidth;
      ctx.strokeStyle = "#22d3ee";
      ctx.lineWidth = 2;
      ctx.beginPath();
      ctx.moveTo(px, 0);
      ctx.lineTo(px, canvas.height);
      ctx.stroke();
      ctx.lineWidth = 1;
    }
  }

  function setupPianoRollEvents() {
    const canvas = document.getElementById("pianoRollCanvas");
    const pr = state.pianoRoll;

    function hitNote(phrase, mx, my) {
      const notes = phrase.payload.notes || [];
      for (let i = notes.length - 1; i >= 0; i--) {
        const n = notes[i];
        const x = pr.keyWidth + Number(n.start_beat) * pr.beatWidth;
        const w = Math.max(12, Number(n.dur_beats) * pr.beatWidth - 2);
        const y = 24 + (pr.maxPitch - Number(n.pitch)) * pr.rowHeight + 1;
        const h = pr.rowHeight - 2;
        if (mx >= x && mx <= x + w && my >= y && my <= y + h) {
          return { idx: i, isResize: mx >= x + w - 9 };
        }
      }
      return null;
    }

    function focusPianoRoll() {
      const active = document.activeElement;
      if (active && active !== canvas && typeof active.blur === "function") {
        active.blur();
      }
      canvas.focus({ preventScroll: true });
    }

    canvas.parentElement?.addEventListener("mousedown", () => {
      focusPianoRoll();
    });

    canvas.addEventListener("contextmenu", (e) => {
      e.preventDefault();
      focusPianoRoll();
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase || phrase.is_immutable) return;
      const rect = canvas.getBoundingClientRect();
      const hit = hitNote(phrase, e.clientX - rect.left, e.clientY - rect.top);
      if (hit) {
        phrase.payload.notes.splice(hit.idx, 1);
        pr.selectedNoteIdx = -1;
        drawPianoRoll();
        updateFinnishAlignment(phrase);
        scheduleNodeSave(phrase.id, phrase.payload);
      }
    });

    canvas.addEventListener("dragstart", (e) => e.preventDefault());
    canvas.addEventListener("mousedown", (e) => {
      focusPianoRoll();
      if (e.button !== 0) return;
      // BUG-004 fix: stop browser drag/text selection from grabbing the window
      e.preventDefault();
      window.getSelection()?.removeAllRanges();
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase) return;
      if (phrase.is_immutable) {
        showToast("Derived phrase is immutable — click 'Thaw Editable Copy' to edit notes.");
        return;
      }
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      if (my < 24) return;
      // Clicking the left piano keys auditions that pitch!
      if (mx < pr.keyWidth) {
        const pitch = Math.max(pr.minPitch, Math.min(pr.maxPitch, pr.maxPitch - Math.floor((my - 24) / pr.rowHeight)));
        melodyPlayer.previewNote(pitch, 0.28);
        return;
      }

      const hit = hitNote(phrase, mx, my);
      if (hit) {
        pr.selectedNoteIdx = hit.idx;
        pr.dragNoteIdx = hit.idx;
        pr.dragMode = hit.isResize ? "resize" : "move";
        pr.dragStartX = mx;
        pr.dragStartY = my;
        pr.origNote = structuredClone(phrase.payload.notes[hit.idx]);
        drawPianoRoll();
        return;
      }

      // Click empty lane -> add note quantized to active Snap resolution + audition pitch
      const snap = Math.max(0.25, pr.snapBeats || 0.5);
      const beat = Math.max(0, Math.floor(((mx - pr.keyWidth) / pr.beatWidth) / snap) * snap);
      const pitch = Math.max(pr.minPitch, Math.min(pr.maxPitch, pr.maxPitch - Math.floor((my - 24) / pr.rowHeight)));
      const dur = Math.max(snap, Math.min(1, snap >= 1 ? snap : 1));
      phrase.payload.notes.push({ start_beat: String(beat), dur_beats: String(dur), pitch, velocity: 96 });
      phrase.payload.notes.sort((a, b) => Number(a.start_beat) - Number(b.start_beat));
      pr.selectedNoteIdx = phrase.payload.notes.findIndex((n) => Number(n.start_beat) === beat && n.pitch === pitch);
      melodyPlayer.previewNote(pitch, 0.22);
      drawPianoRoll();
      updateFinnishAlignment(phrase);
      scheduleNodeSave(phrase.id, phrase.payload);
    });

    window.addEventListener("mousemove", (e) => {
      if (!pr.dragMode) return;
      e.preventDefault();
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase || pr.dragNoteIdx < 0) return;
      const rect = canvas.getBoundingClientRect();
      const mx = e.clientX - rect.left;
      const my = e.clientY - rect.top;
      const snap = Math.max(0.25, pr.snapBeats || 0.5);
      const dBeats = Math.round(((mx - pr.dragStartX) / pr.beatWidth) / snap) * snap;
      const note = phrase.payload.notes[pr.dragNoteIdx];
      if (!note) return;

      if (pr.dragMode === "resize") {
        note.dur_beats = String(Math.max(snap, Number(pr.origNote.dur_beats) + dBeats));
      } else {
        const dPitch = -Math.round((my - pr.dragStartY) / pr.rowHeight);
        const newPitch = Math.max(pr.minPitch, Math.min(pr.maxPitch, Number(pr.origNote.pitch) + dPitch));
        if (newPitch !== note.pitch) {
          melodyPlayer.previewNote(newPitch, 0.16);
        }
        note.start_beat = String(Math.max(0, Number(pr.origNote.start_beat) + dBeats));
        note.pitch = newPitch;
      }
      drawPianoRoll();
    });

    window.addEventListener("mouseup", () => {
      if (!pr.dragMode) return;
      const phrase = getNode(state.selectedPhraseId);
      pr.dragMode = null;
      pr.dragNoteIdx = -1;
      if (phrase) {
        phrase.payload.notes.sort((a, b) => Number(a.start_beat) - Number(b.start_beat));
        scheduleNodeSave(phrase.id, phrase.payload);
        updateFinnishAlignment(phrase);
      }
    });
  }

  // ==================== LENS 2: SUPER-INSTRUMENT CONFIGS (VOICES) ====================

  function renderVoicesLens() {
    const voices = nodesByKind("voice");
    const adapters = state.data?.adapters || {};
    const engines = state.data?.engines || ["acestep", "guide_synth"];
    const reals = nodesByKind("realization");
    const phrases = nodesByKind("phrase");

    document.getElementById("voicesCountBadge").textContent = String(voices.length);
    const listEl = document.getElementById("voicesList");
    listEl.innerHTML = "";

    for (const v of voices) {
      const item = document.createElement("div");
      item.className = `voice-item ${v.id === state.selectedVoiceId ? "selected" : ""}`;
      const cap = resolveVoiceCaptionText(v);
      item.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:6px">
          <strong>${v.name || v.payload.name}</strong>
          <span class="badge ${v.payload.role === "vocal" ? "badge-derived" : "badge-ok"}">${v.payload.role}</span>
        </div>
        <div class="muted" style="font-size:11px"><code>${v.payload.engine_id}</code> · <code>${v.payload.model_ref || "auto"}</code></div>
        <div class="muted" style="font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${cap || "(no caption)"}</div>
      `;
      item.addEventListener("click", async () => {
        await flushAllPendingSaves();
        selectEntity(v.id);
        renderVoicesLens();
      });
      listEl.appendChild(item);
    }

    const v = getNode(state.selectedVoiceId);
    const titleEl = document.getElementById("voiceEditorTitle");
    const roleBadge = document.getElementById("voiceEditorRoleBadge");
    const bodyEl = document.getElementById("voiceEditorBody");
    if (!v) {
      titleEl.textContent = "Instrument Configuration";
      roleBadge.textContent = "—";
      bodyEl.innerHTML = `<p class="muted">Create or select a Super-Instrument on the left.</p>`;
      return;
    }

    const p = v.payload;
    const capNode = p.caption_node_id ? getNode(p.caption_node_id) : null;
    const capText = resolveVoiceCaptionText(v);
    const namedCaptions = namedNodesByKind("text").filter((t) => (t.payload.role || "") !== "key");
    const knownAdapters = Object.keys(adapters);
    const curModelRef = p.model_ref || "";
    const adapterOpts = [
      `<option value="">(Auto default by role)</option>`,
      ...knownAdapters.map((k) => {
        const info = adapters[k];
        return `<option value="${k}" ${k === curModelRef ? "selected" : ""}>${k} (${info.role} · ${info.base_model}${info.has_lyric_encoder_lora ? " · Dual-LoRA" : ""})</option>`;
      }),
      ...(curModelRef && !knownAdapters.includes(curModelRef) ? [`<option value="${curModelRef}" selected>${curModelRef} (custom)</option>`] : []),
    ].join("");

    const dp = p.default_params || {};
    const voiceLib = state.data?.voice_library || [];
    const stemInsts = state.data?.stem_instruments || ["piano", "electric_piano", "acoustic_guitar", "electric_guitar", "bass", "violin", "cello", "strings", "woodwind", "brass", "organ", "synth_pad"];
    const curRefPath = String(p.reference_audio_path || "");
    const curLibItem = voiceLib.find((x) => x.path === curRefPath);
    const isSVS = p.engine_id === "finnish_svs";
    const isStem = p.engine_id === "stem_synth";

    titleEl.textContent = `${v.name || p.name} (${v.id})`;
    roleBadge.textContent = p.role;
    roleBadge.className = p.role === "vocal" ? "badge badge-derived" : "badge badge-ok";

    const svsControlsHtml = isSVS ? `
      <div class="insp-section">
        <h4>SVS 2.0 Artist Timbre &amp; Flow Expression</h4>
        <div class="voice-form-grid">
          <div class="voice-field" style="grid-column:span 2">
            <label>Studio Singer Reference (Zero-Shot Timbre)</label>
            <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap">
              <select id="vEditVoiceLib" style="flex:1;min-width:200px">
                <option value="">(Default Neutral Singer)</option>
                ${voiceLib.map((vl) => `<option value="${vl.path.replace(/"/g, "&quot;")}" ${vl.path === curRefPath ? "selected" : ""}>${vl.label}</option>`).join("")}
                ${curRefPath && !curLibItem ? `<option value="${curRefPath.replace(/"/g, "&quot;")}" selected>Custom: ${curRefPath.split("/").pop()}</option>` : ""}
              </select>
              <label class="btn" style="cursor:pointer;font-size:12px;padding:4px 8px;margin:0" title="Upload your own 4-10s dry .wav/.flac vocal sample">
                + Upload WAV/FLAC
                <input type="file" id="vUploadVoiceRef" accept=".wav,.flac,audio/wav,audio/flac" style="display:none" />
              </label>
              ${curLibItem ? `<audio controls src="${curLibItem.preview_url}" style="height:28px;max-width:210px"></audio>` : `<span id="vVoiceLibPreviewSlot" class="muted" style="font-size:11px">Select singer to preview</span>`}
            </div>
          </div>
          <div class="voice-field">
            <label>Expression Mode</label>
            <select id="vpExprMode">
              ${["auto", "flow", "learned", "humanize", "strict"].map((em) => `<option value="${em}" ${(dp.expression_mode || "auto") === em ? "selected" : ""}>${em === "auto" ? "Auto (Humanize 0.35)" : em}</option>`).join("")}
            </select>
          </div>
          <div class="voice-field">
            <label>Expression Strength (<span id="vpExprStrVal">${Number(dp.expression_strength ?? 0.55).toFixed(2)}</span>)</label>
            <input type="range" id="vpExprStrength" min="0" max="1" step="0.05" value="${dp.expression_strength ?? 0.55}" />
          </div>
        </div>
      </div>
    ` : "";

    const stemControlsHtml = isStem ? `
      <div class="insp-section">
        <h4>Stem Synth 2.0 Instrument &amp; Release</h4>
        <div class="voice-form-grid">
          <div class="voice-field">
            <label>Instrument Class (12 Studio Stems)</label>
            <select id="vpStemInst">
              ${stemInsts.map((ic) => `<option value="${ic}" ${(dp.instrument || "piano") === ic ? "selected" : ""}>${ic.replace(/_/g, " ")}</option>`).join("")}
            </select>
          </div>
          <div class="voice-field">
            <label>Natural Release Tail (sec)</label>
            <input type="number" id="vpTailSec" min="0" max="4" step="0.25" value="${dp.tail_sec ?? 1.5}" />
          </div>
        </div>
      </div>
    ` : "";

    bodyEl.innerHTML = `
      <div class="insp-section">
        <h4>Identity &amp; Runnable Configuration</h4>
        <div class="voice-form-grid">
          <div class="voice-field">
            <label>Name ("Mikä tämä soitin on?")</label>
            <input type="text" id="vEditName" value="${(v.name || p.name || "").replace(/"/g, "&quot;")}" />
          </div>
          <div class="voice-field">
            <label>Role</label>
            <select id="vEditRole">
              <option value="instrument" ${p.role === "instrument" ? "selected" : ""}>Instrument (Dry Solo)</option>
              <option value="vocal" ${p.role === "vocal" ? "selected" : ""}>Vocal (Singing / Speech)</option>
            </select>
          </div>
          <div class="voice-field">
            <label>Runnable Engine</label>
            <select id="vEditEngine">
              ${engines.map((e) => `<option value="${e}" ${e === p.engine_id ? "selected" : ""}>${e}</option>`).join("")}
            </select>
          </div>
          <div class="voice-field">
            <label>Model / LoRA Adapter</label>
            <select id="vEditAdapter">${adapterOpts}</select>
          </div>
          <div class="voice-field">
            <label>Custom HF / Local Model Ref</label>
            <input type="text" id="vEditModelCustom" value="${curModelRef.replace(/"/g, "&quot;")}" placeholder="stage5_fi_vocal_xl or hf:henrituhola/..." />
          </div>
          <div class="voice-field">
            <label>Timbre Reference AudioClip (Optional)</label>
            <select id="vEditTimbreRef">
              <option value="">(None — caption only)</option>
              ${reals.map((r) => `<option value="${r.id}" ${r.id === p.timbre_ref_node_id ? "selected" : ""}>${r.label || r.id} (${r.payload.duration_sec}s)</option>`).join("")}
            </select>
          </div>
        </div>
        <div class="insp-actions" style="margin-top:8px">
          <button class="btn btn-sm" id="btnApplyAdapterDefaults">↻ Apply Adapter Recommended Defaults</button>
          <button class="btn btn-sm btn-danger" id="btnDeleteVoice">🗑 Delete Instrument</button>
        </div>
      </div>

      ${svsControlsHtml}
      ${stemControlsHtml}

      <div class="insp-section">
        <div style="display:flex;justify-content:space-between;align-items:center;gap:8px;margin-bottom:6px;flex-wrap:wrap">
          <h4 style="margin:0">Descriptive Caption Text Node</h4>
          <div class="subbar-group">
            <span class="badge ${capNode?.is_named ? "badge-ok" : "badge-muted"}">${capNode?.is_named ? `🏷 ${capNode.name} (Shared)` : "Private Text Node"}</span>
            <button class="btn btn-sm" id="btnNameVoiceCaption" title="Name & share this caption text node">🏷 Name / Share Caption</button>
            <select id="vSharedCaptionPicker" title="Link to an existing named Text node">
              <option value="">Shared caption…</option>
              ${namedCaptions.map((t) => `<option value="${t.id}" ${t.id === p.caption_node_id ? "selected" : ""}>🏷 ${t.name}</option>`).join("")}
            </select>
          </div>
        </div>
        <textarea id="vEditCaption" rows="3" style="width:100%" placeholder="Describe timbre, microphone, articulation, vocal style...">${capText}</textarea>
      </div>

      <div class="insp-section">
        <h4>Inference Parameters</h4>
        <div class="voice-form-grid">
          <div class="voice-field"><label>Steps</label><input type="number" id="vpSteps" min="1" max="100" step="1" value="${dp.steps ?? (isSVS ? 20 : isStem ? 24 : p.role === "vocal" ? 32 : 8)}" /></div>
          <div class="voice-field"><label>Guidance Scale (CFG)</label><input type="number" id="vpCfg" min="0.5" max="12" step="0.1" value="${dp.guidance_scale ?? (isSVS || isStem ? 2.0 : p.role === "vocal" ? 2.6 : 1.0)}" /></div>
          <div class="voice-field"><label>Release Tail (sec)</label><input type="number" id="vpTailSecCommon" min="0" max="4" step="0.25" value="${dp.tail_sec ?? (p.role === "instrument" ? 1.5 : 0)}" /></div>
          <div class="voice-field"><label>Decoder LoRA Scale</label><input type="number" id="vpDecScale" min="0" max="2" step="0.02" value="${dp.decoder_scale ?? (p.role === "vocal" ? 0.82 : 1.0)}" /></div>
          <div class="voice-field"><label>Lyric Encoder LoRA Scale</label><input type="number" id="vpLyrScale" min="0" max="2" step="0.05" value="${dp.lyric_lora_scale ?? 1.0}" /></div>
          <div class="voice-field"><label>Shift</label><input type="number" id="vpShift" min="0.5" max="6" step="0.5" value="${dp.shift ?? 3.0}" /></div>
          <div class="voice-field"><label>ADG Guidance</label>
            <select id="vpAdg">
              <option value="true" ${dp.use_adg !== false ? "selected" : ""}>Enabled (XL / Base)</option>
              <option value="false" ${dp.use_adg === false ? "selected" : ""}>Disabled (Turbo)</option>
            </select>
          </div>
        </div>
      </div>

      <div class="insp-section">
        <h4>Quick Test Audition</h4>
        <div class="subbar-group">
          <label>Test Phrase
            <select id="vTestPhraseSel">
              ${phrases.map((ph) => `<option value="${ph.id}" ${ph.id === state.selectedPhraseId ? "selected" : ""}>${phraseDisplayName(ph)}</option>`).join("")}
            </select>
          </label>
          <button class="btn btn-sm" id="vBtnTestGuide">⚡ Test Guide</button>
          <button class="btn btn-sm btn-accent" id="vBtnTestAceStep">✦ Test Render (ACE-Step)</button>
        </div>
        <div id="vTestResultBar" style="margin-top:8px"></div>
      </div>
    `;

    const saveVoice = (delayMs = 120) => {
      scheduleNodeSave(v.id, v.payload, delayMs);
    };

    document.getElementById("vEditName").addEventListener("change", async (e) => {
      const val = e.target.value.trim();
      if (!val) return;
      v.payload.name = val;
      await api("PUT", `/api/nodes/${encodeURIComponent(v.id)}`, { payload: v.payload, label: val });
      const ren = await api("PATCH", `/api/nodes/${encodeURIComponent(v.id)}/name`, { name: val });
      applyServerState(ren.state);
    });
    document.getElementById("vEditRole").addEventListener("change", (e) => {
      v.payload.role = e.target.value;
      saveVoice(60);
      renderVoicesLens();
    });
    document.getElementById("vEditEngine").addEventListener("change", (e) => {
      v.payload.engine_id = e.target.value;
      if (v.payload.engine_id === "finnish_svs" && !String(v.payload.model_ref || "").includes("svs")) {
        v.payload.model_ref = "finnish_svs_v2";
      } else if (v.payload.engine_id === "stem_synth" && !String(v.payload.model_ref || "").includes("stem")) {
        v.payload.model_ref = "stem_synth_v1";
      }
      saveVoice(60);
      renderVoicesLens();
    });
    const vlSel = document.getElementById("vEditVoiceLib");
    if (vlSel) {
      vlSel.addEventListener("change", (e) => {
        v.payload.reference_audio_path = e.target.value || undefined;
        saveVoice(60);
        renderVoicesLens();
      });
    }
    const vlUp = document.getElementById("vUploadVoiceRef");
    if (vlUp) {
      vlUp.addEventListener("change", async (e) => {
        const file = e.target.files?.[0];
        if (!file) return;
        try {
          setStatus(`Uploading voice reference ${file.name}…`);
          const buf = await file.arrayBuffer();
          const bytes = new Uint8Array(buf);
          let bin = "";
          for (let i = 0; i < bytes.length; i += 0x8000) {
            bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
          }
          const resp = await api("POST", "/api/voice-library/upload", {
            filename: file.name,
            data_base64: btoa(bin),
          });
          if (resp.state) applyServerState(resp.state);
          if (resp.voice?.path) {
            v.payload.reference_audio_path = resp.voice.path;
            saveVoice(40);
          }
          renderVoicesLens();
          setStatus(`Added voice reference "${resp.voice?.label || file.name}" to library.`);
        } catch (err) {
          setStatus(`Voice upload failed: ${err.message || err}`, true);
        }
      });
    }
    const exprModeSel = document.getElementById("vpExprMode");
    if (exprModeSel) {
      exprModeSel.addEventListener("change", (e) => {
        v.payload.default_params = { ...(v.payload.default_params || {}), expression_mode: e.target.value };
        saveVoice(80);
      });
    }
    const exprStrEl = document.getElementById("vpExprStrength");
    if (exprStrEl) {
      exprStrEl.addEventListener("input", (e) => {
        const lbl = document.getElementById("vpExprStrVal");
        if (lbl) lbl.textContent = Number(e.target.value).toFixed(2);
      });
      exprStrEl.addEventListener("change", (e) => {
        v.payload.default_params = { ...(v.payload.default_params || {}), expression_strength: Number(e.target.value) };
        saveVoice(80);
      });
    }
    const stemInstSel = document.getElementById("vpStemInst");
    if (stemInstSel) {
      stemInstSel.addEventListener("change", (e) => {
        v.payload.default_params = { ...(v.payload.default_params || {}), instrument: e.target.value };
        saveVoice(80);
      });
    }
    const tailEl = document.getElementById("vpTailSec");
    if (tailEl) {
      tailEl.addEventListener("change", (e) => {
        v.payload.default_params = { ...(v.payload.default_params || {}), tail_sec: Number(e.target.value || 0) };
        saveVoice(80);
      });
    }
    document.getElementById("vEditAdapter").addEventListener("change", (e) => {
      v.payload.model_ref = e.target.value;
      document.getElementById("vEditModelCustom").value = e.target.value;
      const ad = adapters[e.target.value];
      if (ad?.recommended_params) {
        v.payload.default_params = structuredClone(ad.recommended_params);
        v.payload.role = ad.role || v.payload.role;
      }
      saveVoice(60);
      renderVoicesLens();
    });
    document.getElementById("vEditModelCustom").addEventListener("change", (e) => {
      v.payload.model_ref = e.target.value.trim();
      saveVoice(80);
    });
    document.getElementById("vEditTimbreRef").addEventListener("change", (e) => {
      v.payload.timbre_ref_node_id = e.target.value || undefined;
      saveVoice(60);
    });
    document.getElementById("btnApplyAdapterDefaults").addEventListener("click", () => {
      const ad = adapters[v.payload.model_ref];
      if (!ad?.recommended_params) {
        showToast("No registry defaults found for this model ref.");
        return;
      }
      v.payload.default_params = structuredClone(ad.recommended_params);
      saveVoice(60);
      renderVoicesLens();
      showToast(`Applied recommended defaults for ${v.payload.model_ref}`);
    });
    document.getElementById("btnDeleteVoice").addEventListener("click", async () => {
      await deleteSelectedGraphNode(v);
      renderVoicesLens();
    });

    document.getElementById("vEditCaption").addEventListener("input", (e) => {
      if (capNode && capNode.is_editable) {
        capNode.payload.value = e.target.value;
        scheduleNodeSave(capNode.id, capNode.payload, 200);
      } else {
        v.payload.caption = e.target.value;
        saveVoice(200);
      }
    });
    document.getElementById("btnNameVoiceCaption").addEventListener("click", async () => {
      await flushAllPendingSaves();
      let cid = v.payload.caption_node_id;
      if (!cid || !getNode(cid)) {
        const created = await api("POST", "/api/nodes", {
          kind: "text",
          name: "",
          label: `${v.payload.name} Caption`,
          payload: { value: v.payload.caption || "", language: "en", role: "caption" },
        });
        cid = created.node.id;
        const pCopy = structuredClone(v.payload);
        pCopy.caption_node_id = cid;
        pCopy.caption = "";
        const upd = await api("PUT", `/api/nodes/${encodeURIComponent(v.id)}`, { payload: pCopy });
        applyServerState(upd.state);
      }
      await promptRenameNode(cid, "Mikä tämä kuvaus-tekstisolmu on?");
    });
    document.getElementById("vSharedCaptionPicker").addEventListener("change", async (e) => {
      const cid = e.target.value;
      if (!cid) return;
      await flushAllPendingSaves();
      const pCopy = structuredClone(v.payload);
      pCopy.caption_node_id = cid;
      pCopy.caption = "";
      const upd = await api("PUT", `/api/nodes/${encodeURIComponent(v.id)}`, { payload: pCopy });
      applyServerState(upd.state);
    });

    const syncParams = () => {
      v.payload.default_params = {
        ...(v.payload.default_params || {}),
        steps: Number(document.getElementById("vpSteps").value || 20),
        guidance_scale: Number(document.getElementById("vpCfg").value || 2.0),
        tail_sec: Number(document.getElementById("vpTailSecCommon").value || 0),
        decoder_scale: Number(document.getElementById("vpDecScale").value || 1.0),
        lyric_lora_scale: Number(document.getElementById("vpLyrScale").value || 1.0),
        shift: Number(document.getElementById("vpShift").value || 3.0),
        use_adg: document.getElementById("vpAdg").value === "true",
      };
      saveVoice(140);
    };
    ["vpSteps", "vpCfg", "vpTailSecCommon", "vpDecScale", "vpLyrScale", "vpShift", "vpAdg"].forEach((id) => {
      document.getElementById(id).addEventListener("change", syncParams);
    });

    const runVoiceTest = async (engId) => {
      await flushAllPendingSaves();
      const phId = document.getElementById("vTestPhraseSel").value;
      const resBar = document.getElementById("vTestResultBar");
      resBar.innerHTML = `<span class="badge badge-warn">⏳ Rendering test with ${engId}…</span>`;
      try {
        const res = await api("POST", "/api/commands/render", {
          phrase_id: phId,
          voice_id: v.id,
          engine_id: engId,
          seed: 42,
        });
        state.selectedRealizationId = res.node.id;
        state.selectedNodeId = res.node.id;
        applyServerState(res.state);
        const bar2 = document.getElementById("vTestResultBar");
        if (bar2) {
          bar2.innerHTML = `<span class="badge badge-ok">Rendered ${res.node.id}</span> <audio controls src="${res.audio_url}" style="height:28px;vertical-align:middle"></audio>`;
        }
      } catch (err) {
        const bar2 = document.getElementById("vTestResultBar");
        if (bar2) bar2.innerHTML = `<span class="badge badge-err">${err.message}</span>`;
      }
    };
    document.getElementById("vBtnTestGuide").addEventListener("click", () => runVoiceTest("guide_synth"));
    const vTestPrimBtn = document.getElementById("vBtnTestAceStep");
    if (vTestPrimBtn) {
      const primEng = primaryEngineForVoice(v);
      vTestPrimBtn.textContent = `✦ Render Test (${engineDisplayLabel(primEng)})`;
      vTestPrimBtn.addEventListener("click", () => runVoiceTest(primEng));
    }
  }

  // ==================== LENS 3: TRACKS & ARRANGEMENT (FREE LANES + ROUTING + AUTOMATION) ====================

  function buildAutoPresetPoints(shape, durBeats) {
    const d = Math.max(0.5, Number(durBeats || 4));
    const templates = {
      fade_in: [[0, -18], [1, 0]],
      fade_out: [[0, 0], [1, -18]],
      boost: [[0, 0], [0.5, 3], [1, 0]],
      dip: [[0, 0], [0.5, -6], [1, 0]],
      pan_lr: [[0, -0.8], [1, 0.8]],
      pan_rl: [[0, 0.8], [1, -0.8]],
    };
    const tpl = templates[shape] || templates.fade_in;
    return tpl.map(([frac, val]) => ({ beat: Number((frac * d).toFixed(3)), value: val, interp: "linear" }));
  }

  function ensureTrackLanes(tr) {
    if (!Array.isArray(tr.payload.lanes) || tr.payload.lanes.length === 0) {
      tr.payload.lanes = [{ lane_id: "lane_1", label: "Lane 1", default_channel: "master" }];
    }
    if (!Array.isArray(tr.payload.automations)) {
      tr.payload.automations = [];
    }
    return tr.payload.lanes;
  }

  function estimateSourceDurationBeats(sourceNode, bpm, seen = new Set()) {
    if (!sourceNode || seen.has(sourceNode.id)) return 4;
    if (sourceNode.kind === "realization") {
      return Math.max(0.5, Number(sourceNode.payload.duration_sec || 2) * (bpm / 60));
    }
    if (sourceNode.kind === "track") {
      seen.add(sourceNode.id);
      let maxB = Math.max(4, Number(sourceNode.payload.length_bars || 4) * 4);
      for (const c of sourceNode.payload.clips || []) {
        const sub = getNode(c.source_node_id || c.realization_id);
        maxB = Math.max(maxB, Number(c.start_beat || 0) + estimateSourceDurationBeats(sub, bpm, new Set(seen)));
      }
      return maxB;
    }
    return 4;
  }

  function addSourceToTrack(trackId, sourceId, startBeat, laneId = null) {
    const tr = getNode(trackId);
    const src = getNode(sourceId);
    if (!tr || tr.is_immutable || !src) return;
    if (src.id === tr.id) {
      showToast("Cannot nest a track inside itself!");
      return;
    }
    const lanes = ensureTrackLanes(tr);
    const targetLane = lanes.find((l) => l.lane_id === (laneId || state.selectedLaneId)) || lanes[0];
    const beat = Math.max(0, Math.round(Number(startBeat || 0) * 2) / 2);
    const clipId = `clip_${Date.now().toString(36)}_${Math.floor(Math.random() * 999)}`;
    const defaultCh = targetLane?.default_channel || (src.kind === "track" ? "" : "master");
    const entry = {
      clip_id: clipId,
      source_node_id: src.id,
      lane_id: targetLane.lane_id,
      channel: src.kind === "track" ? "" : defaultCh,
      start_beat: String(beat),
      gain_db: "0",
      trim_start_sec: "0",
      label: src.name || src.label || src.payload.name || src.id,
    };
    if (src.kind === "realization") entry.realization_id = src.id;
    tr.payload.clips.push(entry);

    const bpmNode = getTagNode("project.bpm");
    const bpm = bpmNode ? Math.max(30, Number(bpmNode.payload.value)) : 120;
    const endBars = Math.ceil((beat + estimateSourceDurationBeats(src, bpm)) / 4);
    if (endBars > Number(tr.payload.length_bars || 8)) {
      tr.payload.length_bars = String(endBars);
    }
    state.selectedTrackId = tr.id;
    state.selectedLaneId = targetLane.lane_id;
    state.selectedClipRef = { trackId: tr.id, clipId };
    state.selectedAutoRef = null;
    selectEntity(src.id, { keepTrackSelection: true, keepClipRef: true });
    renderTracksLens();
    scheduleNodeSave(tr.id, tr.payload, 80);
    showToast(`Placed ${entry.label}${entry.channel ? ` → ${entry.channel}` : " (nested stems)"} at beat ${beat}`);
  }

  function renderCurveSvg(points, param, durBeats = 4) {
    if (!Array.isArray(points) || points.length === 0) return "";
    const minV = param === "pan" ? -1 : -24;
    const maxV = param === "pan" ? 1 : 6;
    const span = Math.max(0.5, Number(durBeats || 4));
    const coords = points.map((pt) => {
      const b = Number(pt.beat ?? pt.t ?? 0);
      const v = Number(pt.value ?? pt.v ?? 0);
      const x = Math.max(0, Math.min(100, (b / span) * 100));
      const normY = (v - minV) / Math.max(1e-6, maxV - minV);
      const y = Math.max(4, Math.min(96, (1 - normY) * 100));
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    });
    return `<svg class="placed-auto-svg" viewBox="0 0 100 100" preserveAspectRatio="none"><polyline points="${coords.join(" ")}" fill="none" stroke="#fbbf24" stroke-width="3" vector-effect="non-scaling-stroke" /></svg>`;
  }

  function renderArrangementResultBar() {
    const bar = document.getElementById("arrangementResultBar");
    if (!bar) return;
    const last = state.lastArrangementRender;
    if (!last) {
      bar.innerHTML = `<span class="muted">Click <strong>✦ Render Track × Mixer</strong> to render this Track through the selected Mixer console.</span>`;
      return;
    }
    const lastNode = getNode(last.nodeId);
    const staleHtml = lastNode?.is_stale ? staleBadgeHtml(last.nodeId, "↻ STALE") : `<span class="badge badge-ok">FRESH</span>`;
    const warnHtml = last.unmapped?.length
      ? `<span class="badge badge-warn" title="${last.warnings.join("\n")}">⚠ Unmapped: ${last.unmapped.join(", ")} (passed to Master)</span>`
      : `<span class="badge badge-ok">All channels mapped</span>`;
    bar.innerHTML = `
      ${staleHtml}
      <strong>${last.label}</strong>
      ${warnHtml}
      <audio controls src="${lastNode?.audio_url || last.audioUrl}" style="height:28px"></audio>
    `;
  }

  function renderTracksLens() {
    const tracks = nodesByKind("track");
    const reals = nodesByKind("realization");
    const boards = nodesByKind("mix_board");
    const bpmNode = getTagNode("project.bpm");
    const bpm = bpmNode ? Math.max(30, Number(bpmNode.payload.value)) : 120;
    const bw = state.tracksView.beatWidth;

    const trSel = document.getElementById("tracksActiveSelect");
    if (trSel) {
      trSel.innerHTML = tracks
        .map((t) => `<option value="${t.id}" ${t.id === state.selectedTrackId ? "selected" : ""}>${t.name || t.payload.name}${t.metadata?.active ? " ●" : ""}</option>`)
        .join("");
    }
    const mixSel = document.getElementById("tracksMixerSelect");
    if (mixSel) {
      mixSel.innerHTML = [
        ...boards.map((b) => `<option value="${b.id}" ${b.id === state.selectedBoardId ? "selected" : ""}>${b.name || b.payload.name}${b.tags?.includes("project.master") ? " (#master)" : ""}</option>`),
        `<option value="">(Dry / No Mixer)</option>`,
      ].join("");
    }

    const activeTr = getNode(state.selectedTrackId) || tracks[0] || null;
    const activeBtn = document.getElementById("btnToggleTrackActive");
    if (activeBtn && activeTr) {
      const isAct = activeTr.is_in_use || Boolean(activeTr.metadata?.active);
      activeBtn.textContent = isAct ? "● Active" : "○ Unused";
      activeBtn.className = `badge ${isAct ? "badge-ok" : "badge-muted"}`;
    }

    document.getElementById("clipPaletteCount").textContent = String(reals.length + Math.max(0, tracks.length - 1));
    document.getElementById("tracksBpmBadge").textContent = activeTr
      ? `${bpm} BPM · ${nodeDisplayName(activeTr)} · ${(activeTr.payload.clips || []).length} clip(s) · ${(activeTr.payload.automations || []).length} auto`
      : `${bpm} BPM`;

    // 1) Left Palette: Audio Clips + Reusable Nested Tracks
    const pal = document.getElementById("clipPaletteList");
    pal.innerHTML = "";
    const otherTracks = tracks.filter((t) => t.id !== activeTr?.id);

    if (reals.length === 0 && otherTracks.length === 0) {
      pal.innerHTML = `<div class="muted" style="padding:8px">No audio clips yet.<br/>Render a phrase in <strong>1 · Composer &amp; Lyrics</strong>, then drag clips onto lanes here!</div>`;
    } else {
      for (const r of reals) {
        const card = document.createElement("div");
        const isSelPal = r.id === state.selectedRealizationId || r.id === state.selectedNodeId;
        card.className = `palette-clip ${isSelPal ? "selected" : ""}`;
        card.dataset.nodeId = r.id;
        card.draggable = true;
        const isBounce = ["track.bounce", "mix.bounce", "arrangement.render"].includes(r.origin?.command);
        card.innerHTML = `
          <div class="palette-clip-head">
            <span>${nodeDisplayName(r)}</span>
            ${r.is_stale ? staleBadgeHtml(r.id, "↻ STALE") : `<span class="badge ${isBounce ? "badge-ok" : "badge-derived"}">${r.payload.duration_sec}s</span>`}
          </div>
          <div class="muted" style="font-size:11px">${r.origin?.command || "realization"} · ${r.id}</div>
          <div class="palette-clip-actions">
            <button class="btn btn-sm" data-act="audition">▶</button>
            <button class="btn btn-sm btn-primary" data-act="paste">+ Glue to Lane</button>
          </div>
        `;
        card.addEventListener("click", (e) => {
          if (e.target.closest("button")) return;
          selectEntity(r.id, { keepTrackSelection: true });
          renderTracksLens();
        });
        card.addEventListener("dragstart", (e) => {
          e.dataTransfer.setData("text/plain", r.id);
        });
        card.querySelector('[data-act="audition"]').addEventListener("click", () => {
          selectEntity(r.id, { keepTrackSelection: true });
          renderTracksLens();
          if (r.audio_url) trackPlayer.playSingleUrl(r.audio_url);
        });
        card.querySelector('[data-act="paste"]').addEventListener("click", () => {
          if (!activeTr) return;
          const beat = Number(document.getElementById("clipPasteBeat").value || 0);
          addSourceToTrack(activeTr.id, r.id, beat, state.selectedLaneId);
        });
        pal.appendChild(card);
      }

      if (otherTracks.length > 0) {
        const secTitle = document.createElement("div");
        secTitle.className = "palette-section-title";
        secTitle.textContent = `Reusable Tracks (${otherTracks.length})`;
        pal.appendChild(secTitle);
        for (const ot of otherTracks) {
          const card = document.createElement("div");
          const isSelOt = ot.id === state.selectedNodeId;
          card.className = `palette-clip ${isSelOt ? "selected" : ""}`;
          card.dataset.nodeId = ot.id;
          card.draggable = true;
          card.innerHTML = `
            <div class="palette-clip-head">
              <span>◫ ${ot.name || ot.payload.name}</span>
              <span class="badge badge-derived">${(ot.payload.clips || []).length} clips</span>
            </div>
            <div class="muted" style="font-size:11px">Nested track (keeps per-clip → routes)</div>
            <div class="palette-clip-actions">
              <button class="btn btn-sm btn-primary" data-act="nest">+ Nest Track</button>
            </div>
          `;
          card.addEventListener("click", (e) => {
            if (e.target.closest("button")) return;
            selectEntity(ot.id, { keepTrackSelection: true });
            renderTracksLens();
          });
          card.addEventListener("dragstart", (e) => {
            e.dataTransfer.setData("text/plain", ot.id);
          });
          card.querySelector('[data-act="nest"]').addEventListener("click", () => {
            if (!activeTr) return;
            const beat = Number(document.getElementById("clipPasteBeat").value || 0);
            addSourceToTrack(activeTr.id, ot.id, beat, state.selectedLaneId);
          });
          pal.appendChild(card);
        }
      }
    }

    // 2) Active Track Free Visual Lanes Timeline
    const canvas = document.getElementById("tracksTimelineCanvas");
    if (!activeTr) {
      canvas.innerHTML = `<div class="muted" style="padding:20px">Create a Track (+ Track) to start arranging.</div>`;
      return;
    }
    const lanes = ensureTrackLanes(activeTr);
    if (!state.selectedLaneId || !lanes.some((l) => l.lane_id === state.selectedLaneId)) {
      state.selectedLaneId = lanes[0].lane_id;
    }

    let maxBars = Math.max(12, Number(activeTr.payload.length_bars || 8));
    for (const c of activeTr.payload.clips || []) {
      const sNode = getNode(c.source_node_id || c.realization_id);
      const durBeats = estimateSourceDurationBeats(sNode, bpm);
      maxBars = Math.max(maxBars, Math.ceil((Number(c.start_beat || 0) + durBeats) / 4) + 2);
    }
    for (const a of activeTr.payload.automations || []) {
      maxBars = Math.max(maxBars, Math.ceil((Number(a.start_beat || 0) + Number(a.duration_beats || 4)) / 4) + 2);
    }
    const totalBeats = maxBars * 4;
    const lanePx = totalBeats * bw;
    canvas.style.width = `${state.tracksView.headerWidth + lanePx}px`;

    let rulerBarsHtml = "";
    for (let bar = 0; bar < maxBars; bar++) {
      rulerBarsHtml += `<div class="ruler-bar-mark" style="left:${bar * 4 * bw}px">Bar ${bar + 1}</div>`;
    }
    canvas.innerHTML = `
      <div class="timeline-ruler">
        <div class="timeline-ruler-gutter">Visual Lane</div>
        <div class="timeline-ruler-bars" style="width:${lanePx}px">${rulerBarsHtml}</div>
      </div>
      <div class="timeline-playhead hidden" id="tracksPlayheadLine"></div>
    `;

    const defaultLaneId = lanes[0].lane_id;
    lanes.forEach((laneObj, laneIdx) => {
      const row = document.createElement("div");
      row.className = `track-row ${laneObj.lane_id === state.selectedLaneId ? "selected" : ""}`;

      const hdr = document.createElement("div");
      hdr.className = "track-header";
      const immAttr = activeTr.is_immutable ? "disabled" : "";
      hdr.innerHTML = `
        <div class="track-header-top">
          <input type="text" class="lane-label-input" value="${(laneObj.label || laneObj.lane_id).replace(/"/g, "&quot;")}" placeholder="Lane name…" title="Rename visual lane" ${immAttr} />
          <div class="track-header-btns">
            <button type="button" class="icon-btn" data-act="move-lane-up" ${laneIdx === 0 || activeTr.is_immutable ? "disabled" : ""} title="Move lane up">↑</button>
            <button type="button" class="icon-btn" data-act="move-lane-down" ${laneIdx === lanes.length - 1 || activeTr.is_immutable ? "disabled" : ""} title="Move lane down">↓</button>
            ${lanes.length > 1 ? `<button type="button" class="icon-btn" data-act="rm-lane" ${immAttr} title="Remove lane">×</button>` : ""}
          </div>
        </div>
        <div class="strip-key-row" title="Default → channel for new clips dropped on this visual lane">
          <span class="muted">→</span>
          <input type="text" class="strip-key-input lane-def-ch" value="${(laneObj.default_channel || "").replace(/"/g, "&quot;")}" placeholder="master" ${immAttr} />
        </div>
      `;
      hdr.addEventListener("click", (e) => {
        if (["INPUT", "BUTTON"].includes(e.target.tagName)) return;
        state.selectedLaneId = laneObj.lane_id;
        renderTracksLens();
      });
      const labelInp = hdr.querySelector(".lane-label-input");
      labelInp.addEventListener("focus", () => {
        state.selectedLaneId = laneObj.lane_id;
      });
      labelInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          labelInp.blur();
        }
      });
      labelInp.addEventListener("change", (e) => {
        const cleaned = e.target.value.trim();
        if (!cleaned) {
          e.target.value = laneObj.label || laneObj.lane_id;
          return;
        }
        laneObj.label = cleaned;
        renderClipInspectorBar();
        scheduleNodeSave(activeTr.id, activeTr.payload, 80);
      });
      hdr.querySelector('[data-act="move-lane-up"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        e.currentTarget.blur();
        if (laneIdx <= 0 || activeTr.is_immutable) return;
        [lanes[laneIdx - 1], lanes[laneIdx]] = [lanes[laneIdx], lanes[laneIdx - 1]];
        state.selectedLaneId = laneObj.lane_id;
        renderTracksLens();
        scheduleNodeSave(activeTr.id, activeTr.payload, 80);
      });
      hdr.querySelector('[data-act="move-lane-down"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        e.currentTarget.blur();
        if (laneIdx >= lanes.length - 1 || activeTr.is_immutable) return;
        [lanes[laneIdx], lanes[laneIdx + 1]] = [lanes[laneIdx + 1], lanes[laneIdx]];
        state.selectedLaneId = laneObj.lane_id;
        renderTracksLens();
        scheduleNodeSave(activeTr.id, activeTr.payload, 80);
      });
      hdr.querySelector(".lane-def-ch").addEventListener("change", (e) => {
        laneObj.default_channel = e.target.value.trim().toLowerCase().replace(/\s+/g, "_");
        scheduleNodeSave(activeTr.id, activeTr.payload, 80);
      });
      hdr.querySelector('[data-act="rm-lane"]')?.addEventListener("click", (e) => {
        e.stopPropagation();
        e.currentTarget.blur();
        const fallback = lanes.find((l) => l.lane_id !== laneObj.lane_id)?.lane_id || "lane_1";
        for (const c of activeTr.payload.clips || []) {
          if (c.lane_id === laneObj.lane_id) c.lane_id = fallback;
        }
        for (const a of activeTr.payload.automations || []) {
          if (a.lane_id === laneObj.lane_id) a.lane_id = fallback;
        }
        activeTr.payload.lanes = lanes.filter((l) => l.lane_id !== laneObj.lane_id);
        state.selectedLaneId = fallback;
        renderTracksLens();
        scheduleNodeSave(activeTr.id, activeTr.payload, 80);
      });

      const lane = document.createElement("div");
      lane.className = "track-lane";
      lane.dataset.laneId = laneObj.lane_id;
      lane.style.width = `${lanePx}px`;
      lane.addEventListener("dragover", (e) => {
        e.preventDefault();
        lane.classList.add("drag-over");
      });
      lane.addEventListener("dragleave", () => lane.classList.remove("drag-over"));
      lane.addEventListener("drop", (e) => {
        e.preventDefault();
        lane.classList.remove("drag-over");
        const srcId = e.dataTransfer.getData("text/plain");
        if (!srcId) return;
        const rect = lane.getBoundingClientRect();
        const dropBeat = Math.max(0, Math.round(((e.clientX - rect.left) / bw) * 2) / 2);
        addSourceToTrack(activeTr.id, srcId, dropBeat, laneObj.lane_id);
      });

      // Placed Clips (AudioClips or Nested Tracks) belonging to this visual lane
      const laneClips = (activeTr.payload.clips || []).filter((c) => {
        const cid = c.lane_id && lanes.some((l) => l.lane_id === c.lane_id) ? c.lane_id : defaultLaneId;
        return cid === laneObj.lane_id;
      });
      for (const clip of laneClips) {
        const srcId = clip.source_node_id || clip.realization_id;
        const sNode = getNode(srcId);
        const isNested = sNode?.kind === "track";
        let widthPx = 64;
        let leadPx = 0;
        let tailPx = 0;
        let leftPx = Math.max(0, Number(clip.start_beat || 0) * bw);
        let metaTxt = `Beat ${clip.start_beat}`;

        if (isNested) {
          const durBeats = estimateSourceDurationBeats(sNode, bpm);
          widthPx = Math.max(48, durBeats * bw);
          metaTxt = `◫ Nested Track · Beat ${clip.start_beat} · ${(sNode.payload.clips || []).length} clips`;
        } else {
          const rawDurSec = sNode ? Number(sNode.payload.duration_sec || 2) : 2;
          const leadSec = sNode ? Number(sNode.payload.lead_in_sec || 0) : 0;
          const tailSec = sNode ? Number(sNode.payload.tail_sec || 0) : 0;
          const t0 = Number(clip.trim_start_sec || 0);
          const t1 = clip.trim_end_sec != null ? Number(clip.trim_end_sec) : rawDurSec;
          const effDurSec = Math.max(0.2, t1 - t0);
          const effLeadSec = Math.max(0, leadSec - t0);
          widthPx = Math.max(36, effDurSec * (bpm / 60) * bw);
          leadPx = Math.min(widthPx * 0.45, effLeadSec * (bpm / 60) * bw);
          tailPx = Math.min(widthPx * 0.45, tailSec * (bpm / 60) * bw);
          leftPx = Math.max(0, Number(clip.start_beat || 0) * bw - leadPx);
          metaTxt = `Beat ${clip.start_beat} · ${effDurSec.toFixed(1)}s · ${Number(clip.gain_db || 0).toFixed(1)} dB`;
        }

        const block = document.createElement("div");
        const isSel = state.selectedClipRef?.trackId === activeTr.id && state.selectedClipRef?.clipId === clip.clip_id;
        const isBounce = !isNested && ["track.bounce", "mix.bounce", "arrangement.render"].includes(sNode?.origin?.command);
        block.className = `placed-clip ${isNested ? "nested-track" : ""} ${isBounce ? "bounced" : ""} ${sNode?.is_stale ? "stale" : ""} ${isSel ? "selected" : ""}`;
        block.style.left = `${leftPx}px`;
        block.style.width = `${widthPx}px`;
        const routePill = clip.channel
          ? `<span class="clip-route-pill">→ ${clip.channel}</span>`
          : (isNested ? `<span class="clip-route-pill">→ stems</span>` : `<span class="clip-route-pill">→ master</span>`);
        const stalePill = sNode?.is_stale ? ` ${staleBadgeHtml(sNode.id, "↻ STALE")}` : "";
        block.innerHTML = `
          ${leadPx > 2 ? `<div class="clip-lead-zone" style="width:${leadPx}px"></div>` : ""}
          ${tailPx > 2 ? `<div class="clip-tail-zone" style="width:${tailPx}px"></div>` : ""}
          <div class="placed-clip-title">${clip.label || sNode?.name || sNode?.label || srcId}${routePill}${stalePill}</div>
          <div class="placed-clip-meta">${metaTxt}</div>
        `;
        block.addEventListener("mousedown", (e) => {
          if (e.button !== 0 || e.target.closest("[data-refresh-stale]")) return;
          if (document.activeElement && document.activeElement !== document.body) {
            document.activeElement.blur?.();
          }
          e.preventDefault();
          e.stopPropagation();
          state.selectedLaneId = laneObj.lane_id;
          state.selectedClipRef = { trackId: activeTr.id, clipId: clip.clip_id };
          state.selectedAutoRef = null;
          selectEntity(srcId, { keepTrackSelection: true, keepClipRef: true });
          state.dragClip = {
            kind: "clip",
            trackId: activeTr.id,
            itemId: clip.clip_id,
            el: block,
            startX: e.clientX,
            startY: e.clientY,
            origBeat: Number(clip.start_beat || 0),
            origLaneId: laneObj.lane_id,
            curBeat: Number(clip.start_beat || 0),
            curLaneId: laneObj.lane_id,
            leadPx,
            moved: false,
          };
          renderClipInspectorBar();
          document.querySelectorAll(".placed-clip, .placed-auto").forEach((b) => b.classList.remove("selected"));
          block.classList.add("selected");
          document.querySelectorAll("#clipPaletteList .palette-clip").forEach((c) => {
            c.classList.toggle("selected", c.dataset.nodeId === srcId);
          });
        });
        lane.appendChild(block);
      }

      // Placed Automation Curves belonging to this visual lane
      const laneAutos = (activeTr.payload.automations || []).filter((a) => {
        const aid = a.lane_id && lanes.some((l) => l.lane_id === a.lane_id) ? a.lane_id : defaultLaneId;
        return aid === laneObj.lane_id;
      });
      for (const auto of laneAutos) {
        const cNode = getNode(auto.curve_node_id);
        const pts = cNode?.payload?.points || [];
        const leftPx = Math.max(0, Number(auto.start_beat || 0) * bw);
        const widthPx = Math.max(40, Number(auto.duration_beats || 4) * bw);
        const isSel = state.selectedAutoRef?.trackId === activeTr.id && state.selectedAutoRef?.autoId === auto.auto_id;
        const aEl = document.createElement("div");
        aEl.className = `placed-auto ${isSel ? "selected" : ""}`;
        aEl.style.left = `${leftPx}px`;
        aEl.style.width = `${widthPx}px`;
        aEl.innerHTML = `
          ${renderCurveSvg(pts, auto.param, auto.duration_beats)}
          <div class="placed-auto-label">📈 ${auto.channel}.${auto.param}${cNode?.is_named ? ` · 🏷 ${cNode.name}` : ""}</div>
          <div class="placed-auto-label" style="opacity:0.8;font-weight:500">Beat ${auto.start_beat}–${Number(auto.start_beat) + Number(auto.duration_beats)}</div>
        `;
        aEl.addEventListener("mousedown", (e) => {
          if (e.button !== 0) return;
          if (document.activeElement && document.activeElement !== document.body) {
            document.activeElement.blur?.();
          }
          e.preventDefault();
          e.stopPropagation();
          state.selectedLaneId = laneObj.lane_id;
          state.selectedAutoRef = { trackId: activeTr.id, autoId: auto.auto_id };
          state.selectedClipRef = null;
          if (auto.curve_node_id) {
            selectEntity(auto.curve_node_id, { keepTrackSelection: true, keepClipRef: true });
          }
          state.dragClip = {
            kind: "auto",
            trackId: activeTr.id,
            itemId: auto.auto_id,
            el: aEl,
            startX: e.clientX,
            startY: e.clientY,
            origBeat: Number(auto.start_beat || 0),
            origLaneId: laneObj.lane_id,
            curBeat: Number(auto.start_beat || 0),
            curLaneId: laneObj.lane_id,
            leadPx: 0,
            moved: false,
          };
          renderClipInspectorBar();
          document.querySelectorAll(".placed-clip, .placed-auto").forEach((b) => b.classList.remove("selected"));
          aEl.classList.add("selected");
        });
        lane.appendChild(aEl);
      }

      row.appendChild(hdr);
      row.appendChild(lane);
      canvas.appendChild(row);
    });

    updateTracksPlayheadDom();
    renderClipInspectorBar();
    renderArrangementResultBar();
  }

  function renderClipInspectorBar() {
    const bar = document.getElementById("clipInspectorBar");
    if (!bar) return;

    // Case A: Automation curve selected
    if (state.selectedAutoRef) {
      const tr = getNode(state.selectedAutoRef.trackId);
      const auto = tr ? (tr.payload.automations || []).find((a) => a.auto_id === state.selectedAutoRef.autoId) : null;
      if (tr && auto) {
        const cNode = getNode(auto.curve_node_id);
        const lanes = ensureTrackLanes(tr);
        bar.innerHTML = `
          <strong>📈 ${auto.channel}.${auto.param}</strong>
          <label>→ Channel <input type="text" id="autoEditCh" value="${auto.channel}" style="width:86px" /></label>
          <label>Param
            <select id="autoEditParam">
              <option value="gain_db" ${auto.param === "gain_db" ? "selected" : ""}>gain_db</option>
              <option value="pan" ${auto.param === "pan" ? "selected" : ""}>pan</option>
            </select>
          </label>
          <label>Beat <input type="number" id="autoEditBeat" step="0.5" min="0" value="${auto.start_beat}" style="width:62px" /></label>
          <label>Len <input type="number" id="autoEditDur" step="0.5" min="0.5" value="${auto.duration_beats}" style="width:62px" /></label>
          <label>Lane
            <select id="autoEditLane">${lanes.map((l) => `<option value="${l.lane_id}" ${l.lane_id === auto.lane_id ? "selected" : ""}>${l.label || l.lane_id}</option>`).join("")}</select>
          </label>
          ${cNode ? `<button class="btn btn-sm" id="btnNameAutoCurve">🏷 ${cNode.is_named ? cNode.name : "Name Curve"}</button>` : ""}
          <button class="btn btn-sm btn-danger" id="btnRemoveAuto">🗑 Remove</button>
        `;
        const saveAuto = () => {
          scheduleNodeSave(tr.id, tr.payload, 80);
          renderTracksLens();
        };
        document.getElementById("autoEditCh").addEventListener("change", (e) => {
          auto.channel = e.target.value.trim().toLowerCase().replace(/\s+/g, "_") || "master";
          saveAuto();
        });
        document.getElementById("autoEditParam").addEventListener("change", (e) => {
          auto.param = e.target.value;
          saveAuto();
        });
        document.getElementById("autoEditBeat").addEventListener("change", (e) => {
          auto.start_beat = String(Math.max(0, Number(e.target.value || 0)));
          saveAuto();
        });
        document.getElementById("autoEditDur").addEventListener("change", (e) => {
          auto.duration_beats = String(Math.max(0.5, Number(e.target.value || 1)));
          saveAuto();
        });
        document.getElementById("autoEditLane").addEventListener("change", (e) => {
          auto.lane_id = e.target.value;
          saveAuto();
        });
        document.getElementById("btnNameAutoCurve")?.addEventListener("click", () => {
          promptRenameNode(auto.curve_node_id, "Mikä tämä automaatiokäyrä on?");
        });
        document.getElementById("btnRemoveAuto").addEventListener("click", () => {
          tr.payload.automations = (tr.payload.automations || []).filter((a) => a.auto_id !== auto.auto_id);
          state.selectedAutoRef = null;
          renderTracksLens();
          scheduleNodeSave(tr.id, tr.payload, 80);
        });
        return;
      }
    }

    // Case B: Placed clip / nested track selected
    const ref = state.selectedClipRef;
    const tr = ref ? getNode(ref.trackId) : null;
    const clip = tr ? (tr.payload.clips || []).find((c) => c.clip_id === ref.clipId) : null;
    if (!tr || !clip) {
      bar.innerHTML = `<span class="muted">Select a placed clip or automation curve to edit its → channel route, beat, or gain.</span>`;
      return;
    }
    const lanes = ensureTrackLanes(tr);
    const boardKeys = (state.data?.board_channels?.[state.selectedBoardId] || []);
    const datalistOpts = ["master", ...boardKeys].map((k) => `<option value="${k}"></option>`).join("");
    bar.innerHTML = `
      <strong>${clip.label || clip.source_node_id || clip.realization_id}</strong>
      <label>→ Channel
        <input type="text" id="clipEditChannel" list="mixerChannelKeyList" value="${clip.channel || ""}" placeholder="(nested / master)" style="width:96px" />
        <datalist id="mixerChannelKeyList">${datalistOpts}</datalist>
      </label>
      <label>Lane
        <select id="clipEditLane">${lanes.map((l) => `<option value="${l.lane_id}" ${l.lane_id === clip.lane_id ? "selected" : ""}>${l.label || l.lane_id}</option>`).join("")}</select>
      </label>
      <label>Beat <input type="number" id="clipEditBeat" step="0.5" min="0" value="${clip.start_beat}" style="width:62px" /></label>
      <label>Gain dB <input type="number" id="clipEditGain" step="0.5" min="-24" max="12" value="${clip.gain_db}" style="width:62px" /></label>
      <button class="btn btn-sm btn-danger" id="btnRemovePlacedClip">🗑 Remove</button>
    `;
    document.getElementById("clipEditChannel").addEventListener("change", (e) => {
      clip.channel = e.target.value.trim().toLowerCase().replace(/\s+/g, "_");
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
    document.getElementById("clipEditLane").addEventListener("change", (e) => {
      clip.lane_id = e.target.value;
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
    document.getElementById("clipEditBeat").addEventListener("change", (e) => {
      clip.start_beat = String(Math.max(0, Number(e.target.value || 0)));
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
    document.getElementById("clipEditGain").addEventListener("change", (e) => {
      clip.gain_db = String(Number(e.target.value || 0));
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
    document.getElementById("btnRemovePlacedClip").addEventListener("click", () => {
      tr.payload.clips = tr.payload.clips.filter((c) => c.clip_id !== clip.clip_id);
      state.selectedClipRef = null;
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
  }

  async function renderTrackAgainstMixer(trackId = null, mixerId = undefined) {
    await flushAllPendingSaves();
    const tid = trackId || state.selectedTrackId;
    const mid = mixerId !== undefined ? mixerId : state.selectedBoardId;
    if (!tid) {
      showToast("Select a Track first.");
      return;
    }
    showToast("Rendering Track × Mixer (routing, FX, Sends & automation)…", 4500);
    try {
      const res = await api("POST", "/api/commands/render-arrangement", {
        track_id: tid,
        mixer_id: mid || null,
      });
      state.lastArrangementRender = {
        nodeId: res.node.id,
        audioUrl: res.audio_url,
        label: res.node.label || res.node.id,
        warnings: res.warnings || [],
        unmapped: res.unmapped_channels || [],
      };
      state.selectedRealizationId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      const hitTxt = res.cache_hit ? " (cache hit!)" : "";
      const warnTxt = res.unmapped_channels?.length ? ` · ⚠ unmapped: ${res.unmapped_channels.join(", ")}` : "";
      showToast(`Rendered ${res.node.label || res.node.id}${hitTxt}${warnTxt}`, 4500);
    } catch (err) {
      showToast(`Render Track × Mixer failed: ${err.message}`, 5000);
    }
  }

  function setupTrackClipDragEvents() {
    window.addEventListener("mousemove", (e) => {
      const dc = state.dragClip;
      if (!dc) return;
      e.preventDefault();
      const bw = state.tracksView.beatWidth;
      const dx = e.clientX - dc.startX;
      const dy = e.clientY - dc.startY;
      if (Math.abs(dx) > 2 || Math.abs(dy) > 4) dc.moved = true;

      const newBeat = Math.max(0, Math.round((dc.origBeat + dx / bw) * 2) / 2);
      dc.curBeat = newBeat;
      dc.el.style.left = `${Math.max(0, newBeat * bw - (dc.leadPx || 0))}px`;

      // Detect target visual lane vertically and move the dragged element live across rows!
      const laneEls = document.querySelectorAll("#tracksTimelineCanvas .track-lane[data-lane-id]");
      let targetLaneEl = null;
      for (const lEl of laneEls) {
        const rect = lEl.getBoundingClientRect();
        if (e.clientY >= rect.top && e.clientY <= rect.bottom) {
          targetLaneEl = lEl;
          break;
        }
      }
      laneEls.forEach((lEl) => lEl.classList.toggle("drag-over", lEl === targetLaneEl && targetLaneEl.dataset.laneId !== dc.origLaneId));
      if (targetLaneEl && targetLaneEl.dataset.laneId && targetLaneEl.dataset.laneId !== dc.curLaneId) {
        dc.curLaneId = targetLaneEl.dataset.laneId;
        targetLaneEl.appendChild(dc.el);
      }
    });

    window.addEventListener("mouseup", () => {
      const dc = state.dragClip;
      if (!dc) return;
      state.dragClip = null;
      document.querySelectorAll("#tracksTimelineCanvas .track-lane.drag-over").forEach((lEl) => lEl.classList.remove("drag-over"));
      if (dc.moved) {
        const tr = getNode(dc.trackId);
        if (!tr) return;
        const list = dc.kind === "auto" ? (tr.payload.automations || []) : (tr.payload.clips || []);
        const idKey = dc.kind === "auto" ? "auto_id" : "clip_id";
        const item = list.find((x) => x[idKey] === dc.itemId);
        if (item) {
          item.start_beat = String(dc.curBeat);
          if (dc.curLaneId) {
            item.lane_id = dc.curLaneId;
            state.selectedLaneId = dc.curLaneId;
          }
          renderTracksLens();
          scheduleNodeSave(tr.id, tr.payload, 80);
        }
      }
    });
  }

  async function bounceSelectedTrack(explicitTrackId = null) {
    await flushAllPendingSaves();
    const tid = explicitTrackId || state.selectedTrackId;
    if (!tid) return;
    showToast("Bouncing track to 48 kHz WAV clip…");
    try {
      const res = await api("POST", "/api/commands/bounce-track", { track_id: tid });
      state.selectedRealizationId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      const hitTxt = res.cache_hit ? " (idempotent cache hit!)" : "";
      showToast(`Bounced ${res.node.label || res.node.id}${hitTxt} — now available in Clips, Graph & Mixer!`, 4000);
    } catch (err) {
      showToast(`Bounce failed: ${err.message}`, 4500);
    }
  }

  // ==================== LENS 3: PROVENANCE GRAPH ====================

  function computeNodePositions(nodes) {
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const depthMemo = new Map();
    function getDepth(id, seen = new Set()) {
      if (depthMemo.has(id)) return depthMemo.get(id);
      if (seen.has(id)) return 0;
      seen.add(id);
      const n = byId.get(id);
      if (!n) return 0;
      let d = 0;
      if (n.kind === "fx_chain") d = 2;
      else if (n.kind === "track") d = 2;
      else if (n.kind === "mix_channel") d = 3;
      else if (n.kind === "mix_board" || n.kind === "mix_chain") d = 4;
      else if (n.upstream && n.upstream.length) {
        d = 1 + Math.max(...n.upstream.map((u) => getDepth(u, seen)));
      } else if (n.origin?.type === "thaw") {
        d = 1 + getDepth(n.origin.source_node_id, seen);
      }
      depthMemo.set(id, d);
      return d;
    }

    const columns = new Map();
    const positions = new Map();
    for (const n of nodes) {
      if (n.metadata && typeof n.metadata.x === "number" && typeof n.metadata.y === "number") {
        positions.set(n.id, { x: n.metadata.x, y: n.metadata.y });
      } else {
        const col = getDepth(n.id);
        const row = columns.get(col) || 0;
        columns.set(col, row + 1);
        positions.set(n.id, { x: 36 + col * 270, y: 36 + row * 124 });
      }
    }
    return positions;
  }

  function renderProvenanceGraph() {
    const allNodes = state.data?.nodes || [];
    const unnamedCount = allNodes.filter((n) => !n.is_named && !n.is_derived).length;
    const badgeEl = document.getElementById("unnamedCountBadge");
    if (badgeEl) badgeEl.textContent = String(unnamedCount);
    // Hide private unnamed source nodes by default (named & derived audio clips stay visible)
    const nodes = state.showUnnamedNodes ? allNodes : allNodes.filter((n) => n.is_named || n.is_derived);
    const activeStaleCount = (state.data?.active_stale_nodes || []).length;
    const totalStaleCount = (state.data?.stale_nodes || []).length;
    const unusedTakeCount = (state.data?.unused_takes || []).length;
    const refreshAllBtn = document.getElementById("btnRefreshAllStale");
    if (refreshAllBtn) {
      refreshAllBtn.textContent = `↻ Refresh Active Stale (${activeStaleCount}${totalStaleCount > activeStaleCount ? ` / ${totalStaleCount} tot` : ""})`;
      refreshAllBtn.disabled = activeStaleCount === 0;
    }
    const pruneBtn = document.getElementById("btnPruneUnused");
    if (pruneBtn) {
      pruneBtn.textContent = `🧹 Prune Unused (${unusedTakeCount})`;
      pruneBtn.disabled = unusedTakeCount === 0;
    }
    const layer = document.getElementById("dagNodesLayer");
    const svg = document.getElementById("dagEdgesSvg");
    const posMap = computeNodePositions(nodes);

    // Draw SVG edges (Derivation = solid indigo, ThawOrigin = dashed amber)
    const edgePaths = [];
    for (const n of nodes) {
      const dst = posMap.get(n.id);
      if (!dst) continue;
      if (n.origin?.type === "derivation") {
        for (const upId of n.upstream || []) {
          const src = posMap.get(upId);
          if (!src) continue;
          const x1 = src.x + 210, y1 = src.y + 38;
          const x2 = dst.x, y2 = dst.y + 38;
          const cx = (x1 + x2) / 2;
          edgePaths.push(
            `<path d="M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}" fill="none" stroke="${n.is_stale ? "#ef4444" : "#6366f1"}" stroke-width="2" opacity="0.85" />`
          );
        }
      } else if (n.origin?.type === "thaw") {
        const src = posMap.get(n.origin.source_node_id);
        if (src) {
          const x1 = src.x + 210, y1 = src.y + 38;
          const x2 = dst.x, y2 = dst.y + 38;
          const cx = (x1 + x2) / 2;
          edgePaths.push(
            `<path d="M${x1},${y1} C${cx},${y1} ${cx},${y2} ${x2},${y2}" fill="none" stroke="#f59e0b" stroke-width="2" stroke-dasharray="6,4" />`
          );
        }
      }
    }
    svg.innerHTML = edgePaths.join("");

    layer.innerHTML = "";
    for (const n of nodes) {
      const pos = posMap.get(n.id);
      const el = document.createElement("div");
      const cls = ["dag-node"];
      if (n.is_derived) cls.push("derived");
      else if (n.is_thawed) cls.push("thawed");
      if (n.is_stale) cls.push("stale");
      if (n.id === state.selectedNodeId) cls.push("selected");
      el.className = cls.join(" ");
      el.style.left = `${pos.x}px`;
      el.style.top = `${pos.y}px`;
      el.dataset.nodeId = n.id;

      const summary =
        n.kind === "decimal" ? `${n.payload.value} ${n.payload.unit || ""}` :
        n.kind === "text" ? `"${n.payload.value}"` :
        n.kind === "phrase" ? `${n.payload.notes.length} notes · ${n.payload.length_bars} bars` :
        n.kind === "voice" ? `${n.payload.role} · ${n.payload.model_ref || "auto"}` :
        n.kind === "fx_chain" ? `${(n.payload.modules || []).length} FX module(s)` :
        n.kind === "curve" ? `${(n.payload.points || []).length} pts · ${n.payload.interpolation || "linear"} ${n.payload.unit || ""}` :
        n.kind === "track" ? `${(n.payload.clips || []).length} clip(s) · ${(n.payload.automations || []).length} auto` :
        n.kind === "mix_board" ? `${(n.payload.channel_ids || []).length} channel(s)` :
        n.kind === "realization" ? `${n.payload.duration_sec}s · ${n.origin?.command || ""}` :
        n.payload.name || n.id;

      const badges = [];
      if (n.is_stale && n.is_in_use) badges.push(staleBadgeHtml(n.id, "↻ STALE · ACTIVE", "badge-err"));
      else if (n.is_stale) badges.push(staleBadgeHtml(n.id, "↻ STALE · unused", "badge-warn"));
      else if (n.is_derived && n.is_in_use) badges.push(`<span class="badge badge-ok">● IN USE</span>`);
      else if (n.is_derived) badges.push(`<span class="badge badge-derived">🔒 ${n.origin.output_key}</span>`);
      else if (n.is_thawed) badges.push(`<span class="badge badge-warn">THAWED</span>`);
      else if (!n.is_named) badges.push(`<span class="badge badge-muted">private</span>`);

      const tagPills = (n.tags || []).map((t) => `<span class="badge badge-tag">#${t}</span>`).join("");

      el.innerHTML = `
        <div class="dag-node-top">
          <span class="dag-node-kind">${n.kind}</span>
          <span>${badges.join("")}</span>
        </div>
        <div class="dag-node-title">${n.name || n.label || n.payload.name || n.id}</div>
        <div class="dag-node-sub">${summary}</div>
        ${tagPills ? `<div class="dag-node-tags">${tagPills}</div>` : ""}
      `;

      el.addEventListener("mousedown", (e) => {
        if (e.target.closest("[data-refresh-stale]")) return;
        selectEntity(n.id);
        renderInspector();
        document.querySelectorAll(".dag-node").forEach((d) => d.classList.toggle("selected", d.dataset.nodeId === n.id));
        state.dragGraph = {
          nodeId: n.id,
          el,
          startX: e.clientX,
          startY: e.clientY,
          origX: pos.x,
          origY: pos.y,
          moved: false,
        };
      });
      layer.appendChild(el);
    }
    renderInspector();
  }

  function setupGraphDragEvents() {
    window.addEventListener("mousemove", (e) => {
      const dg = state.dragGraph;
      if (!dg) return;
      const dx = e.clientX - dg.startX;
      const dy = e.clientY - dg.startY;
      if (Math.abs(dx) > 3 || Math.abs(dy) > 3) dg.moved = true;
      const nx = Math.max(12, Math.round(dg.origX + dx));
      const ny = Math.max(12, Math.round(dg.origY + dy));
      dg.el.style.left = `${nx}px`;
      dg.el.style.top = `${ny}px`;
      dg.curX = nx;
      dg.curY = ny;
    });

    window.addEventListener("mouseup", async () => {
      const dg = state.dragGraph;
      if (!dg) return;
      state.dragGraph = null;
      if (dg.moved) {
        const node = getNode(dg.nodeId);
        if (node) {
          node.metadata = { ...(node.metadata || {}), x: dg.curX, y: dg.curY };
          renderProvenanceGraph();
          await api("PATCH", `/api/nodes/${encodeURIComponent(dg.nodeId)}/metadata`, { x: dg.curX, y: dg.curY }).catch(() => {});
        }
      }
    });
  }

  function renderInspector() {
    const node = getNode(state.selectedNodeId);
    const titleEl = document.getElementById("inspectorTitle");
    const kindEl = document.getElementById("inspectorKindBadge");
    const bodyEl = document.getElementById("inspectorBody");
    if (!node) {
      titleEl.textContent = "Node Inspector";
      kindEl.textContent = "—";
      bodyEl.innerHTML = `<p class="muted">Click any node in the Provenance Graph to inspect its recipe, tags, hashes, or thaw/fork it.</p>`;
      return;
    }

    titleEl.textContent = nodeDisplayName(node);
    kindEl.textContent = node.kind;
    const voices = nodesByKind("voice");

    let originHtml = `<span class="badge badge-ok">Editable Source Node</span>`;
    if (node.origin?.type === "derivation") {
      originHtml = `
        <span class="badge badge-derived">Immutable Derivation</span>
        ${node.is_stale ? staleBadgeHtml(node.id, "↻ STALE") : `<span class="badge badge-ok">FRESH</span>`}
        <div style="margin-top:6px"><strong>Command:</strong> <code>${node.origin.command}</code> · <strong>Output:</strong> <code>${node.origin.output_key}</code></div>
        <div><strong>Inputs:</strong> <code>${JSON.stringify(node.origin.inputs)}</code></div>
        <div><strong>Recipe Hash:</strong> <span class="hash-mono">${node.origin.recipe_hash.slice(0, 16)}…</span></div>
      `;
    } else if (node.origin?.type === "thaw") {
      originHtml = `
        <span class="badge badge-warn">Thawed Editable Copy</span>
        <div style="margin-top:6px"><strong>Thawed from:</strong> <code>${node.origin.source_node_id}</code>
        ${node.thaw_source_changed ? ` <span class="badge badge-warn">Source changed</span>` : ""}</div>
      `;
    }

    const actions = [];
    if (node.is_derived && node.is_stale) {
      actions.push(`<button class="btn btn-sm btn-accent" id="inspBtnRefresh">↻ Refresh Stale Node</button>`);
    }
    if (node.is_derived) {
      actions.push(`<button class="btn btn-sm" id="inspBtnThaw">❄ Thaw Editable Copy</button>`);
    }
    if (node.is_thawed) {
      actions.push(`<button class="btn btn-sm" id="inspBtnDetach">✂ Detach ThawOrigin</button>`);
    }
    const downCount = (node.downstream || []).length;
    const delLabel = downCount > 0 ? `🗑 Delete (+${downCount} downstream)` : "🗑 Delete Node";
    actions.push(`<button class="btn btn-sm btn-danger" id="inspBtnDelete">${delLabel}</button>`);
    if (node.kind === "realization" && node.is_derived) {
      const opts = voices.map((v) => `<option value="${v.id}">${voiceDisplayName(v)}</option>`).join("");
      actions.push(`
        <div style="display:flex;gap:6px;width:100%;margin-top:6px">
          <select id="inspForkVoice" style="flex:1">${opts}</select>
          <button class="btn btn-sm btn-accent" id="inspBtnFork">⑂ Fork Render</button>
        </div>
      `);
    }

    const tagBadges = (node.tags || [])
      .map((t) => `<span class="badge badge-tag">#${t} <button class="link-btn" data-unbind-tag="${t}">×</button></span>`)
      .join(" ");

    bodyEl.innerHTML = `
      <div class="insp-section">
        <h4>Identity &amp; Documentation ("Mikä tämä on?")</h4>
        <div><strong>ID:</strong> <code>${node.id}</code> <span class="badge ${node.is_named ? "badge-ok" : "badge-muted"}">${node.is_named ? "Named · Shared" : "Unnamed · Private"}</span></div>
        <div style="display:flex;gap:6px;margin:6px 0">
          <input type="text" id="inspDocName" value="${(node.name || "").replace(/"/g, "&quot;")}" placeholder="Anna nimi jakamista varten..." style="flex:1" />
          <button class="btn btn-sm" id="inspBtnRename">Save Name</button>
        </div>
        <div><strong>Content Hash:</strong> <span class="hash-mono">${node.content_hash.slice(0, 16)}…</span></div>
        <div style="margin-top:6px">${originHtml}</div>
        ${actions.length ? `<div class="insp-actions" style="margin-top:8px">${actions.join("")}</div>` : ""}
      </div>

      <div class="insp-section">
        <h4>Named DAG Tags</h4>
        <div style="display:flex;flex-wrap:wrap;gap:4px;margin-bottom:6px">${tagBadges || `<span class="muted">No tags bound</span>`}</div>
        <div style="display:flex;gap:6px">
          <input type="text" id="inspNewTag" placeholder="e.g. project.bpm" style="flex:1" />
          <button class="btn btn-sm" id="inspBtnBindTag">Bind Tag</button>
        </div>
      </div>

      ${node.audio_url ? `<div class="insp-section"><h4>Audio Preview</h4><audio controls src="${node.audio_url}" style="width:100%"></audio></div>` : ""}

      <div class="insp-section">
        <h4>Payload ${node.is_immutable ? "(Read-Only)" : "(Editable JSON)"}</h4>
        <textarea id="inspPayloadJson" rows="9" style="width:100%;font-family:ui-monospace,monospace" ${node.is_immutable ? "readonly" : ""}>${JSON.stringify(node.payload, null, 2)}</textarea>
        ${node.is_editable ? `<button class="btn btn-sm btn-primary" id="inspBtnSavePayload" style="margin-top:6px">Save Payload</button>` : ""}
      </div>
    `;

    document.getElementById("inspBtnRename")?.addEventListener("click", async () => {
      const val = document.getElementById("inspDocName").value.trim();
      try {
        const res = await api("PATCH", `/api/nodes/${encodeURIComponent(node.id)}/name`, { name: val });
        applyServerState(res.state);
        showToast(val ? `Named "${val}" (now shareable)` : `Cleared name (now private)`);
      } catch (err) {
        showToast(err.message, 4500);
      }
    });
    document.getElementById("inspBtnRefresh")?.addEventListener("click", (e) => {
      refreshStaleNodeById(node.id, e.currentTarget);
    });
    document.getElementById("inspBtnDelete")?.addEventListener("click", async () => {
      await deleteSelectedGraphNode(node);
    });
    document.getElementById("inspBtnThaw")?.addEventListener("click", async () => {
      const res = await api("POST", `/api/nodes/${encodeURIComponent(node.id)}/thaw`, {});
      applyServerState(res.state);
      selectEntity(res.node.id);
      renderAll();
      showToast(`Thawed editable copy: ${res.node.id}`);
    });
    document.getElementById("inspBtnDetach")?.addEventListener("click", async () => {
      const res = await api("POST", `/api/nodes/${encodeURIComponent(node.id)}/detach-thaw`, {});
      applyServerState(res.state);
      showToast(`Detached ThawOrigin on ${node.id}`);
    });
    document.getElementById("inspBtnFork")?.addEventListener("click", async () => {
      const voiceId = document.getElementById("inspForkVoice").value;
      showToast("Forking realization…");
      const res = await api("POST", `/api/nodes/${encodeURIComponent(node.id)}/fork`, {
        voice_id: voiceId,
        engine_id: "guide_synth",
      });
      applyServerState(res.state);
      selectEntity(res.node.id);
      renderAll();
      showToast(`Forked sibling realization: ${res.node.id}`);
    });
    document.getElementById("inspBtnBindTag")?.addEventListener("click", async () => {
      const tag = document.getElementById("inspNewTag").value.trim();
      if (!tag) return;
      const res = await api("POST", "/api/tags", { tag, node_id: node.id });
      applyServerState(res.state);
      showToast(`Bound #${tag} → ${node.id}`);
    });
    bodyEl.querySelectorAll("[data-unbind-tag]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tag = btn.dataset.unbindTag;
        const res = await api("DELETE", `/api/tags/${encodeURIComponent(tag)}`);
        applyServerState(res.state);
      });
    });
    document.getElementById("inspBtnSavePayload")?.addEventListener("click", async () => {
      try {
        const parsed = JSON.parse(document.getElementById("inspPayloadJson").value);
        const res = await api("PUT", `/api/nodes/${encodeURIComponent(node.id)}`, { payload: parsed });
        applyServerState(res.state);
        showToast(`Updated ${node.id}`);
      } catch (err) {
        showToast(err.message, 4000);
      }
    });
  }

  // ==================== LENS 4: RECURSIVE MIXBOARD, DYNAMIC SENDS & MODULAR FX RACK ====================

  const FX_MODULE_SPECS = {
    hpf: { title: "High-Pass Filter", defaults: { type: "hpf", enabled: true, freq_hz: 80 }, fields: [["freq_hz", "Freq Hz", 20, 300, 5]] },
    eq3: {
      title: "3-Band EQ",
      defaults: { type: "eq3", enabled: true, low_db: 0, mid_db: 0, high_db: 0 },
      fields: [["low_db", "Low dB", -12, 12, 0.5], ["mid_db", "Mid dB", -12, 12, 0.5], ["high_db", "High dB", -12, 12, 0.5]],
    },
    comp: {
      title: "Compressor",
      defaults: { type: "comp", enabled: true, threshold_db: -18, ratio: 3, attack_ms: 12, release_ms: 140 },
      fields: [["threshold_db", "Thresh dB", -36, 0, 1], ["ratio", "Ratio", 1, 12, 0.5], ["attack_ms", "Attack ms", 2, 80, 2]],
    },
    drive: { title: "Drive / Warmth", defaults: { type: "drive", enabled: true, amount: 0.25 }, fields: [["amount", "Drive", 0, 1, 0.05]] },
    chorus: {
      title: "Chorus / Width",
      defaults: { type: "chorus", enabled: true, depth_ms: 6, rate_hz: 0.8, wet: 0.3 },
      fields: [["wet", "Wet", 0, 1, 0.05], ["depth_ms", "Depth ms", 1, 16, 0.5], ["rate_hz", "Rate Hz", 0.1, 4, 0.1]],
    },
    delay: {
      title: "Delay (+Tail)",
      defaults: { type: "delay", enabled: true, time_ms: 350, feedback: 0.35, wet: 0.25 },
      fields: [["time_ms", "Time ms", 50, 900, 10], ["feedback", "Feedback", 0, 0.8, 0.05], ["wet", "Wet", 0, 1, 0.05]],
    },
    room: {
      title: "Room Reverb (+Tail)",
      defaults: { type: "room", enabled: true, wet: 0.25, decay_sec: 1.5 },
      fields: [["wet", "Wet", 0, 1, 0.02], ["decay_sec", "Decay s", 0.3, 4.5, 0.1]],
    },
    limiter: { title: "Limiter", defaults: { type: "limiter", enabled: true, ceiling_db: -1 }, fields: [["ceiling_db", "Ceiling dB", -6, 0, 0.2]] },
  };

  function updateDecimalNodeOrField(stripNode, nodeKey, fallbackKey, newVal) {
    const nid = stripNode.payload?.[nodeKey];
    if (nid) {
      const decNode = getNode(nid);
      if (decNode && decNode.is_editable) {
        decNode.payload.value = String(newVal);
        scheduleNodeSave(decNode.id, decNode.payload, 140);
        return;
      }
    }
    stripNode.payload[fallbackKey] = String(newVal);
    scheduleNodeSave(stripNode.id, stripNode.payload, 140);
  }

  function buildStripSendsHtml(stripNode, allTargets) {
    const sends = Array.isArray(stripNode.payload.sends) ? stripNode.payload.sends : [];
    const targetOpts = allTargets
      .filter((t) => t.id !== stripNode.id)
      .map((t) => `<option value="${t.id}">${t.name || t.payload.name || t.id} (${t.kind === "mix_board" ? "Board" : "Ch"})</option>`)
      .join("");

    const activeHtml = sends.map((s, idx) => {
      const lvlNode = s.level_node_id ? getNode(s.level_node_id) : null;
      const lvlVal = lvlNode ? Number(lvlNode.payload.value) : Number(s.level ?? 0.25);
      const tgtOpts = allTargets
        .filter((t) => t.id !== stripNode.id)
        .map((t) => `<option value="${t.id}" ${t.id === s.target_channel_id ? "selected" : ""}>${t.name || t.payload.name || t.id}</option>`)
        .join("");
      return `
        <div class="send-slot" data-send-idx="${idx}">
          <select class="send-target-sel">${tgtOpts}</select>
          <input class="send-lvl-slider" type="range" min="0" max="1" step="0.02" value="${lvlVal}" title="Send level ${Math.round(lvlVal * 100)}%" />
          ${lvlNode ? `<button class="icon-btn ${lvlNode.is_named ? "named" : ""}" data-name-node="${lvlNode.id}" title="Name/share send level">🏷</button>` : ""}
          <button class="icon-btn send-rm-btn" title="Remove send">×</button>
        </div>
      `;
    }).join("");

    return `
      <div class="sends-box">
        <div class="sends-box-title">Sends (${sends.length})</div>
        ${activeHtml}
        <div class="send-slot">
          <select class="send-add-sel" title="Add Send to any Channel or MixBoard">
            <option value="">+ Send to channel…</option>
            ${targetOpts}
          </select>
        </div>
      </div>
    `;
  }

  function wireStripSendEvents(stripEl, stripNode) {
    const sends = Array.isArray(stripNode.payload.sends) ? stripNode.payload.sends : [];
    stripEl.querySelectorAll("[data-send-idx]").forEach((row) => {
      const idx = Number(row.dataset.sendIdx);
      const s = sends[idx];
      if (!s) return;
      row.querySelector(".send-target-sel").addEventListener("change", (e) => {
        s.target_channel_id = e.target.value;
        scheduleNodeSave(stripNode.id, stripNode.payload, 80);
      });
      row.querySelector(".send-lvl-slider").addEventListener("input", (e) => {
        const val = String(e.target.value);
        if (s.level_node_id && getNode(s.level_node_id)) {
          const ln = getNode(s.level_node_id);
          ln.payload.value = val;
          scheduleNodeSave(ln.id, ln.payload, 140);
        } else {
          s.level = val;
          scheduleNodeSave(stripNode.id, stripNode.payload, 140);
        }
      });
      row.querySelector(".send-rm-btn").addEventListener("click", () => {
        stripNode.payload.sends = sends.filter((_, i) => i !== idx);
        renderMixer();
        scheduleNodeSave(stripNode.id, stripNode.payload, 80);
      });
    });

    stripEl.querySelector(".send-add-sel")?.addEventListener("change", async (e) => {
      const targetId = e.target.value;
      if (!targetId) return;
      await flushAllPendingSaves();
      try {
        const lvlRes = await api("POST", "/api/nodes", {
          kind: "decimal",
          name: "",
          payload: { value: "0.25", unit: "send" },
        });
        const cur = getNode(stripNode.id);
        const p = structuredClone(cur.payload);
        const curSends = Array.isArray(p.sends) ? p.sends : [];
        curSends.push({
          send_id: `send_${Date.now().toString(36)}`,
          target_channel_id: targetId,
          level_node_id: lvlRes.node.id,
          pre_fader: false,
        });
        p.sends = curSends;
        const upd = await api("PUT", `/api/nodes/${encodeURIComponent(stripNode.id)}`, { payload: p });
        applyServerState(upd.state);
      } catch (err) {
        showToast(err.message, 4500);
        renderMixer();
      }
    });
  }

  function renderMixer() {
    const boards = nodesByKind("mix_board");
    const tracks = nodesByKind("track");
    const boardSel = document.getElementById("mixerBoardSelect");
    if (boardSel) {
      boardSel.innerHTML = boards
        .map((b) => `<option value="${b.id}" ${b.id === state.selectedBoardId ? "selected" : ""}>${b.name || b.payload.name}${b.tags?.includes("project.master") ? " (#master)" : ""}</option>`)
        .join("");
    }
    const mixTrSel = document.getElementById("mixerTrackSelect");
    if (mixTrSel) {
      mixTrSel.innerHTML = tracks
        .map((t) => `<option value="${t.id}" ${t.id === state.selectedTrackId ? "selected" : ""}>${t.name || t.payload.name}</option>`)
        .join("");
    }

    const activeBoard = getNode(state.selectedBoardId) || boards[0] || null;
    const activeTr = getNode(state.selectedTrackId) || tracks[0] || null;
    const routedCounts = (activeTr && state.data?.track_routing?.[activeTr.id]) || {};
    const boardKeys = new Set((activeBoard && state.data?.board_channels?.[activeBoard.id]) || []);

    // Unmapped channels banner (1-click "+ Add <key> Strip"!)
    const unmappedBar = document.getElementById("unmappedChannelsBar");
    if (unmappedBar) {
      const unmappedKeys = Object.keys(routedCounts).filter((k) => k !== "master" && !boardKeys.has(k));
      if (unmappedKeys.length > 0 && activeBoard) {
        unmappedBar.classList.remove("hidden");
        unmappedBar.innerHTML = `
          <strong>⚠ Unmapped channels in "${activeTr.name || activeTr.payload.name}":</strong>
          ${unmappedKeys.map((k) => `<span class="unmapped-chip"><code>→ ${k}</code> (${routedCounts[k]} clip${routedCounts[k] > 1 ? "s" : ""}) <button class="btn btn-sm btn-primary" data-add-unmapped="${k}">+ Add Strip</button></span>`).join("")}
        `;
        unmappedBar.querySelectorAll("[data-add-unmapped]").forEach((btn) => {
          btn.addEventListener("click", async () => {
            const key = btn.dataset.addUnmapped;
            const title = key.replace(/_/g, " ").replace(/\b\w/g, (c) => c.toUpperCase());
            const res = await api("POST", "/api/commands/create-channel", {
              board_id: activeBoard.id,
              name: title,
              channel_key: key,
            });
            state.selectedChannelId = res.node.id;
            applyServerState(res.state);
            showToast(`Added Mixer strip "${title}" (→ ${key})`);
          });
        });
      } else {
        unmappedBar.classList.add("hidden");
        unmappedBar.innerHTML = "";
      }
    }

    // Show latest Track × Mixer audio player in Mixer subbar too
    const bounceBar = document.getElementById("mixBounceResultBar");
    if (bounceBar && state.lastArrangementRender) {
      const lastNode = getNode(state.lastArrangementRender.nodeId);
      const stHtml = lastNode?.is_stale
        ? staleBadgeHtml(state.lastArrangementRender.nodeId, "↻ STALE")
        : `<span class="badge badge-ok">${state.lastArrangementRender.label}</span>`;
      bounceBar.innerHTML = `${stHtml} <audio controls src="${lastNode?.audio_url || state.lastArrangementRender.audioUrl}" style="height:28px"></audio>`;
    }

    const container = document.getElementById("channelStrips");
    const allSendTargets = [...nodesByKind("mix_channel"), ...boards];
    const namedDecimals = namedNodesByKind("decimal");

    container.innerHTML = "";
    const childIds = activeBoard ? (activeBoard.payload.channel_ids || []) : nodesByKind("mix_channel").map((c) => c.id);
    const childStrips = childIds.map((id) => getNode(id)).filter(Boolean);

    for (const ch of childStrips) {
      const p = ch.payload;
      const isSubBoard = ch.kind === "mix_board";
      const gainVal = resolveChannelParam(ch, "gain_node_id", "gain_db", 0);
      const panVal = resolveChannelParam(ch, "pan_node_id", "pan", 0);
      const gainNode = p.gain_node_id ? getNode(p.gain_node_id) : null;
      const panNode = p.pan_node_id ? getNode(p.pan_node_id) : null;
      const chKey = p.channel_key || (p.name || "").toLowerCase().replace(/\s+/g, "_");
      const clipHits = routedCounts[chKey] || 0;

      const strip = document.createElement("div");
      strip.className = `strip ${ch.id === state.selectedChannelId ? "selected" : ""} ${isSubBoard ? "master" : ""}`;
      strip.innerHTML = `
        <div class="strip-title">
          <input type="text" class="strip-name-input" value="${(ch.name || p.name || "").replace(/"/g, "&quot;")}" placeholder="Channel name…" title="Rename channel (zero-stale, undoable)" />
          <span class="strip-db-readout muted" style="font-size:11px;flex-shrink:0">${gainVal.toFixed(1)} dB</span>
          <button type="button" class="icon-btn strip-del-btn" title="${isSubBoard ? "Remove submix from this MixBoard" : "Delete channel (Ctrl+Z undoable)"}">${isSubBoard ? "×" : "🗑"}</button>
        </div>
        ${isSubBoard ? `<div class="muted" style="font-size:11px">Submix MixBoard (${(p.channel_ids || []).length} ch)</div>` : `
          <div class="strip-key-row" title="Track clips with → ${chKey} route automatically into this strip">
            <span class="muted">→</span>
            <input type="text" class="strip-key-input strip-ch-key" value="${chKey.replace(/"/g, "&quot;")}" />
            <span class="badge ${clipHits > 0 ? "badge-ok" : "badge-muted"}" style="font-size:10px">${clipHits > 0 ? `${clipHits} clip${clipHits > 1 ? "s" : ""}` : "ready"}</span>
          </div>
        `}
        <div class="meter-fader-row">
          <div class="meter-bar"><div class="meter-fill" data-meter-id="${ch.id}"></div></div>
          <input class="v-fader" type="range" min="-24" max="6" step="0.5" value="${gainVal}" />
        </div>
        <div class="strip-param-row">
          <span class="muted">Vol</span>
          ${gainNode ? `<button class="icon-btn ${gainNode.is_named ? "named" : ""}" data-name-node="${gainNode.id}" title="${gainNode.is_named ? `Shared: ${gainNode.name}` : "Name/share Volume node"}">🏷${gainNode.is_named ? ` ${gainNode.name}` : ""}</button>` : ""}
          ${namedDecimals.length ? `<select class="link-gain-sel" title="Link Volume to a named Decimal node"><option value="">link…</option>${namedDecimals.map((d) => `<option value="${d.id}" ${d.id === p.gain_node_id ? "selected" : ""}>${d.name} (${d.payload.value})</option>`).join("")}</select>` : ""}
        </div>
        <div class="strip-param-row">
          <span class="muted">Pan</span>
          <input class="pan-slider" type="range" min="-1" max="1" step="0.05" value="${panVal}" />
          ${panNode ? `<button class="icon-btn ${panNode.is_named ? "named" : ""}" data-name-node="${panNode.id}" title="Name/share Pan node">🏷</button>` : ""}
        </div>
        ${buildStripSendsHtml(ch, allSendTargets)}
        <div class="ms-row">
          <button class="ms-btn ${p.mute ? "active-mute" : ""}" data-act="mute">M</button>
          <button class="ms-btn ${p.solo ? "active-solo" : ""}" data-act="solo">S</button>
        </div>
      `;

      strip.addEventListener("click", (e) => {
        if (["SELECT", "INPUT", "BUTTON", "SUMMARY"].includes(e.target.tagName)) return;
        selectEntity(ch.id);
        renderMixer();
      });
      const stripNameInp = strip.querySelector(".strip-name-input");
      stripNameInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          stripNameInp.blur();
        }
      });
      stripNameInp.addEventListener("change", async (e) => {
        const nextName = e.target.value.trim();
        const curName = ch.name || p.name || "";
        if (!nextName) {
          e.target.value = curName;
          showToast("Channel name cannot be empty");
          return;
        }
        if (nextName === curName) return;
        try {
          await flushAllPendingSaves();
          const res = await api("PATCH", `/api/nodes/${encodeURIComponent(ch.id)}/name`, { name: nextName });
          applyServerState(res.state);
          showToast(`Renamed channel to "${nextName}"`);
        } catch (err) {
          e.target.value = curName;
          showToast(err.message, 4500);
        }
      });
      strip.querySelector(".strip-del-btn").addEventListener("click", async (e) => {
        e.stopPropagation();
        e.currentTarget.blur();
        await flushAllPendingSaves();
        if (isSubBoard && activeBoard && activeBoard.is_editable) {
          const bp = structuredClone(activeBoard.payload);
          bp.channel_ids = (bp.channel_ids || []).filter((cid) => cid !== ch.id);
          const res = await api("PUT", `/api/nodes/${encodeURIComponent(activeBoard.id)}`, { payload: bp });
          if (state.selectedChannelId === ch.id) state.selectedChannelId = activeBoard.id;
          applyServerState(res.state);
          showToast(`Removed submix "${ch.name || p.name}" from ${activeBoard.name || activeBoard.payload.name}`);
          return;
        }
        try {
          const res = await api("POST", "/api/commands/delete-channel", { channel_id: ch.id });
          const delSet = new Set(res.deleted_ids || [ch.id]);
          if (delSet.has(state.selectedChannelId)) state.selectedChannelId = activeBoard?.id || null;
          if (delSet.has(state.selectedNodeId)) state.selectedNodeId = activeBoard?.id || null;
          applyServerState(res.state);
          showToast(`Deleted channel "${ch.name || p.name}" — press Ctrl+Z to undo`);
        } catch (err) {
          showToast(`Delete channel failed: ${err.message}`, 4500);
        }
      });
      strip.querySelector(".strip-ch-key")?.addEventListener("change", (e) => {
        const clean = e.target.value.trim().toLowerCase().replace(/\s+/g, "_");
        if (!clean) return;
        ch.payload.channel_key = clean;
        scheduleNodeSave(ch.id, ch.payload, 80);
      });
      strip.querySelector(".v-fader").addEventListener("input", (e) => {
        strip.querySelector(".strip-title span.muted").textContent = `${Number(e.target.value).toFixed(1)} dB`;
        updateDecimalNodeOrField(ch, "gain_node_id", "gain_db", e.target.value);
        audioMixer.syncAllLiveParams();
      });
      strip.querySelector(".link-gain-sel")?.addEventListener("change", (e) => {
        if (!e.target.value) return;
        ch.payload.gain_node_id = e.target.value;
        scheduleNodeSave(ch.id, ch.payload, 60);
      });
      strip.querySelector(".pan-slider").addEventListener("input", (e) => {
        updateDecimalNodeOrField(ch, "pan_node_id", "pan", e.target.value);
        audioMixer.syncAllLiveParams();
      });
      strip.querySelector('[data-act="mute"]').addEventListener("click", () => {
        ch.payload.mute = !ch.payload.mute;
        audioMixer.syncAllLiveParams();
        scheduleNodeSave(ch.id, ch.payload, 60);
        renderMixer();
      });
      strip.querySelector('[data-act="solo"]').addEventListener("click", () => {
        ch.payload.solo = !ch.payload.solo;
        audioMixer.syncAllLiveParams();
        scheduleNodeSave(ch.id, ch.payload, 60);
        renderMixer();
      });
      strip.querySelectorAll("[data-name-node]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          promptRenameNode(btn.dataset.nameNode, "Mikä tämä parametri on?");
        });
      });
      wireStripSendEvents(strip, ch);
      container.appendChild(strip);
    }

    // Active MixBoard Output Strip (a MixBoard IS itself a Channel!)
    if (activeBoard) {
      const mGain = resolveChannelParam(activeBoard, "gain_node_id", "gain_db", 0);
      const mLufs = resolveChannelParam(activeBoard, "target_lufs_node_id", "target_lufs", -14);
      const mGainNode = activeBoard.payload.gain_node_id ? getNode(activeBoard.payload.gain_node_id) : null;
      const mStrip = document.createElement("div");
      mStrip.className = `strip master ${activeBoard.id === state.selectedChannelId ? "selected" : ""}`;
      mStrip.innerHTML = `
        <div class="strip-title">
          <input type="text" class="strip-name-input" value="${(activeBoard.name || activeBoard.payload.name || "").replace(/"/g, "&quot;")}" placeholder="Board name…" title="Rename MixBoard (zero-stale, undoable)" />
          <span class="badge badge-tag" style="flex-shrink:0">${activeBoard.tags?.includes("project.master") ? "#master" : "Board"}</span>
        </div>
        <div class="muted" style="font-size:11px">Target: ${mLufs} LUFS · ${(activeBoard.payload.channel_ids || []).length} ch</div>
        <div class="meter-fader-row">
          <div class="meter-bar"><div class="meter-fill" data-meter-id="__master__"></div></div>
          <input class="v-fader" id="masterFader" type="range" min="-18" max="6" step="0.5" value="${mGain}" />
        </div>
        <div class="strip-param-row" style="justify-content:center">
          <span id="masterGainDbLabel">${mGain.toFixed(1)} dB</span>
          ${mGainNode ? `<button class="icon-btn ${mGainNode.is_named ? "named" : ""}" data-name-node="${mGainNode.id}" title="Name/share board gain">🏷</button>` : ""}
        </div>
        ${buildStripSendsHtml(activeBoard, allSendTargets)}
      `;
      mStrip.addEventListener("click", (e) => {
        if (["SELECT", "INPUT", "BUTTON"].includes(e.target.tagName)) return;
        selectEntity(activeBoard.id);
        renderMixer();
      });
      const mNameInp = mStrip.querySelector(".strip-name-input");
      mNameInp.addEventListener("keydown", (e) => {
        if (e.key === "Enter") {
          e.preventDefault();
          mNameInp.blur();
        }
      });
      mNameInp.addEventListener("change", async (e) => {
        const nextName = e.target.value.trim();
        const curName = activeBoard.name || activeBoard.payload.name || "";
        if (!nextName) {
          e.target.value = curName;
          return;
        }
        if (nextName === curName) return;
        try {
          await flushAllPendingSaves();
          const res = await api("PATCH", `/api/nodes/${encodeURIComponent(activeBoard.id)}/name`, { name: nextName });
          applyServerState(res.state);
          showToast(`Renamed MixBoard to "${nextName}"`);
        } catch (err) {
          e.target.value = curName;
          showToast(err.message, 4500);
        }
      });
      mStrip.querySelector("#masterFader").addEventListener("input", (e) => {
        const lbl = mStrip.querySelector("#masterGainDbLabel");
        if (lbl) lbl.textContent = `${Number(e.target.value).toFixed(1)} dB`;
        updateDecimalNodeOrField(activeBoard, "gain_node_id", "gain_db", e.target.value);
        audioMixer.syncAllLiveParams();
      });
      mStrip.querySelectorAll("[data-name-node]").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          e.stopPropagation();
          promptRenameNode(btn.dataset.nameNode, "Mikä tämä parametri on?");
        });
      });
      wireStripSendEvents(mStrip, activeBoard);
      container.appendChild(mStrip);
    }

    renderFxRack();
  }

  function renderFxRack() {
    const ch = getNode(state.selectedChannelId);
    const title = document.getElementById("fxRackTitle");
    const scopeBadge = document.getElementById("fxChainScopeBadge");
    const sharedPicker = document.getElementById("fxSharedPicker");
    const presetPicker = document.getElementById("fxPresetPicker");
    const grid = document.getElementById("fxModules");
    if (!ch || !["mix_channel", "mix_board"].includes(ch.kind)) {
      title.textContent = "Channel FX Rack";
      grid.innerHTML = `<span class="muted">Select any channel or MixBoard strip above to edit its modular FX rack.</span>`;
      return;
    }

    const fxNode = ch.payload.fx_chain_node_id ? getNode(ch.payload.fx_chain_node_id) : null;
    title.textContent = `FX Rack — ${ch.name || ch.payload.name}`;
    if (scopeBadge) {
      if (fxNode && fxNode.is_named) {
        scopeBadge.textContent = `🏷 ${fxNode.name} (Shared)`;
        scopeBadge.className = "badge badge-ok";
      } else {
        scopeBadge.textContent = fxNode ? "Private FX" : "Inline FX";
        scopeBadge.className = "badge badge-muted";
      }
    }

    const namedFx = namedNodesByKind("fx_chain");
    if (sharedPicker) {
      sharedPicker.innerHTML = `<option value="">Use Shared FX…</option>` +
        namedFx.map((f) => `<option value="${f.id}" ${f.id === ch.payload.fx_chain_node_id ? "selected" : ""}>🏷 ${f.name} (${(f.payload.modules || []).length})</option>`).join("");
    }
    const presets = state.data?.fx_presets || {};
    if (presetPicker) {
      presetPicker.innerHTML = `<option value="">Role Preset…</option>` +
        Object.keys(presets).map((k) => `<option value="${k}">${k.replace(/_/g, " ")}</option>`).join("");
    }

    const modules = fxNode ? (fxNode.payload.modules || []) : (ch.payload.fx || []);
    const saveFx = (delayMs = 140) => {
      if (fxNode) {
        fxNode.payload.modules = modules;
        scheduleNodeSave(fxNode.id, fxNode.payload, delayMs);
      } else {
        ch.payload.fx = modules;
        scheduleNodeSave(ch.id, ch.payload, delayMs);
      }
      audioMixer.syncAllLiveParams();
    };

    const sidechainSources = [
      ...nodesByKind("mix_channel"),
      ...nodesByKind("mix_board"),
      ...nodesByKind("track"),
      ...nodesByKind("realization"),
    ].filter((n) => n.id !== ch.id);

    if (modules.length === 0) {
      grid.innerHTML = `<span class="muted" style="padding:10px">Empty FX chain — pick a <strong>Role Preset</strong> or click <strong>+ Add FX…</strong> above!</span>`;
      return;
    }

    grid.innerHTML = "";
    modules.forEach((mod, idx) => {
      const spec = FX_MODULE_SPECS[mod.type] || { title: mod.type.toUpperCase(), fields: [] };
      const card = document.createElement("div");
      card.className = `fx-card ${mod.enabled ? "" : "bypassed"}`;
      const scHtml = mod.type === "comp" ? `
        <label class="fx-row" title="Multi-input sidechain detector (e.g. duck piano from Lead Vocal)">
          <span>Sidechain</span>
          <select class="fx-sc-sel" style="flex:1;font-size:11px;padding:2px">
            <option value="">(Self)</option>
            ${sidechainSources.map((s) => `<option value="${s.id}" ${s.id === mod.sidechain_node_id ? "selected" : ""}>${s.name || s.label || s.payload.name || s.id}</option>`).join("")}
          </select>
        </label>
      ` : "";

      card.innerHTML = `
        <div class="fx-card-head">
          <span>${idx + 1} · ${spec.title}</span>
          <span style="display:flex;gap:3px;align-items:center">
            <input type="checkbox" class="fx-enable" ${mod.enabled ? "checked" : ""} title="Enable / Bypass" />
            <button class="icon-btn fx-left" ${idx === 0 ? "disabled" : ""} title="Move left">←</button>
            <button class="icon-btn fx-right" ${idx === modules.length - 1 ? "disabled" : ""} title="Move right">→</button>
            <button class="icon-btn fx-del" title="Remove module">×</button>
          </span>
        </div>
        ${scHtml}
        ${spec.fields.map(([k, lbl, min, max, step]) => `
          <label class="fx-row">
            <span>${lbl}</span>
            <input type="range" data-key="${k}" min="${min}" max="${max}" step="${step}" value="${mod[k] ?? min}" />
            <span class="fx-val">${mod[k] ?? min}</span>
          </label>
        `).join("")}
      `;

      card.querySelector(".fx-enable").addEventListener("change", (e) => {
        mod.enabled = e.target.checked;
        card.classList.toggle("bypassed", !mod.enabled);
        saveFx(80);
      });
      card.querySelector(".fx-left")?.addEventListener("click", () => {
        if (idx <= 0) return;
        [modules[idx - 1], modules[idx]] = [modules[idx], modules[idx - 1]];
        saveFx(60);
        renderFxRack();
      });
      card.querySelector(".fx-right")?.addEventListener("click", () => {
        if (idx >= modules.length - 1) return;
        [modules[idx], modules[idx + 1]] = [modules[idx + 1], modules[idx]];
        saveFx(60);
        renderFxRack();
      });
      card.querySelector(".fx-del").addEventListener("click", () => {
        modules.splice(idx, 1);
        saveFx(60);
        renderFxRack();
      });
      card.querySelector(".fx-sc-sel")?.addEventListener("change", (e) => {
        mod.sidechain_node_id = e.target.value || undefined;
        saveFx(60);
      });
      card.querySelectorAll("input[type=range]").forEach((slider) => {
        slider.addEventListener("input", (e) => {
          const k = e.target.dataset.key;
          mod[k] = Number(e.target.value);
          e.target.nextElementSibling.textContent = e.target.value;
          saveFx(140);
        });
      });
      grid.appendChild(card);
    });
  }

  // ==================== MASTER RENDER & EVENT WIRING ====================

  function renderAll(opts = {}) {
    if (!state.data) return;
    renderTopbar();
    // BUG-012 fix: never destroy DOM sliders/faders/knobs while the user is actively dragging a control!
    if (opts.preserveFocus && state.isDraggingControl) {
      state.deferredRenderAfterDrag = true;
      return;
    }
    const activeEl = document.activeElement;
    const isInteractiveFocus = activeEl && ["INPUT", "TEXTAREA", "SELECT"].includes(activeEl.tagName);
    const editingInVoices = opts.preserveFocus && isInteractiveFocus && document.getElementById("voiceEditorBody")?.contains(activeEl);
    const editingInInspector = opts.preserveFocus && isInteractiveFocus && document.getElementById("nodeInspector")?.contains(activeEl);
    const editingInMixer = opts.preserveFocus && isInteractiveFocus && document.getElementById("lens-mixer")?.contains(activeEl);
    const editingInTracks = opts.preserveFocus && isInteractiveFocus && document.getElementById("lens-tracks")?.contains(activeEl);
    const editingInComposer = opts.preserveFocus && isInteractiveFocus && document.getElementById("lens-composer")?.contains(activeEl);

    if (state.activeLens === "composer") {
      if (!editingInComposer) renderComposerControls();
      else drawPianoRoll();
    }
    if (state.activeLens === "voices" && !editingInVoices) renderVoicesLens();
    if (state.activeLens === "tracks" && !editingInTracks) renderTracksLens();
    if (state.activeLens === "graph" && !editingInInspector) renderProvenanceGraph();
    if (state.activeLens === "mixer" && !editingInMixer) renderMixer();
  }

  function scrollSelectedIntoViewForLens(lens) {
    requestAnimationFrame(() => {
      if (lens === "graph") {
        const el = document.querySelector("#dagNodesLayer .dag-node.selected");
        if (el) el.scrollIntoView({ block: "center", inline: "center", behavior: "smooth" });
      } else if (lens === "tracks") {
        const el = document.querySelector("#clipPaletteList .palette-clip.selected");
        if (el) el.scrollIntoView({ block: "nearest" });
      } else if (lens === "voices") {
        const el = document.querySelector("#voicesList .voice-item.selected");
        if (el) el.scrollIntoView({ block: "nearest" });
      } else if (lens === "composer" && state.phraseRendersOpen) {
        const el = document.querySelector("#phraseRendersBody .phrase-render-row.selected");
        if (el) el.scrollIntoView({ block: "nearest" });
      }
    });
  }

  async function switchLens(lens) {
    await flushAllPendingSaves();
    state.activeLens = lens;
    persistSelectionState();
    document.querySelectorAll(".lens-btn").forEach((b) => b.classList.toggle("active", b.dataset.lens === lens));
    document.querySelectorAll(".lens-panel").forEach((p) => p.classList.toggle("active", p.id === `lens-${lens}`));
    renderAll();
    scrollSelectedIntoViewForLens(lens);
  }

  function primaryEngineForVoice(voice) {
    const eid = voice?.payload?.engine_id;
    return eid && eid !== "guide_synth" ? eid : "acestep";
  }

  function engineDisplayLabel(engineId) {
    if (engineId === "finnish_svs") return "SVS 2.0";
    if (engineId === "stem_synth") return "Stem Synth 2.0";
    if (engineId === "acestep") return "ACE-Step";
    return engineId || "ACE-Step";
  }

  async function runRender(engineId) {
    await flushAllPendingSaves();
    const phrase = getNode(state.selectedPhraseId);
    const voice = getNode(state.selectedVoiceId);
    if (!phrase || !voice) return;
    const seed = Math.round(Number(document.getElementById("composerSeed").value || 42));
    const aceBtn = document.getElementById("btnRenderAceStep");
    const guideBtn = document.getElementById("btnPreviewGuide");
    if (aceBtn) aceBtn.disabled = true;
    if (guideBtn) guideBtn.disabled = true;
    if (engineId !== "guide_synth" && aceBtn) aceBtn.textContent = `⏳ Rendering ${engineDisplayLabel(engineId)}…`;
    const toastMsg = engineId === "guide_synth"
      ? "Rendering instant guide preview…"
      : engineId === "finnish_svs"
        ? "Rendering with Finnish SVS 2.0 (~1–2 s warm on XPU/CUDA)…"
        : "Rendering with ACE-Step (cold load ~25s, warm ~5–15s on XPU)…";
    showToast(toastMsg, 6000);
    try {
      const res = await api("POST", "/api/commands/render", {
        phrase_id: phrase.id,
        voice_id: voice.id,
        seed,
        engine_id: engineId,
      });
      state.selectedRealizationId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      const hitTxt = res.cache_hit ? " (idempotent cache hit!)" : "";
      const warnTxt = res.warnings?.length ? ` · ⚠ ${res.warnings[0]}` : "";
      showToast(`Rendered ${res.node.id}${hitTxt}${warnTxt}`, 4000);
    } catch (err) {
      const bar = document.getElementById("renderResultBar");
      if (bar) bar.innerHTML = `<span class="badge badge-err">Render failed</span> <span>${err.message}</span>`;
      showToast(`Render error: ${err.message}`, 6000);
    } finally {
      if (aceBtn) {
        aceBtn.disabled = false;
        aceBtn.textContent = `✦ Render ${engineDisplayLabel(primaryEngineForVoice(getNode(state.selectedVoiceId)))}`;
      }
      if (guideBtn) guideBtn.disabled = false;
    }
  }

  async function deleteSelectedGraphNode(node, { confirmCascade = false } = {}) {
    if (!node) return;
    await flushAllPendingSaves();
    const downCount = (node.downstream || []).length;
    const hasDown = downCount > 0;
    if (confirmCascade && hasDown) {
      const ok = window.confirm(
        `Delete "${nodeDisplayName(node)}" and its ${downCount} derived node(s)? (Press Ctrl+Z to undo)`
      );
      if (!ok) return false;
    }
    const url = `/api/nodes/${encodeURIComponent(node.id)}${hasDown ? "?cascade=true" : ""}`;
    try {
      const res = await api("DELETE", url);
      const deletedSet = new Set(res.deleted_ids || [node.id]);
      if (deletedSet.has(state.selectedNodeId)) state.selectedNodeId = null;
      if (deletedSet.has(state.selectedRealizationId)) state.selectedRealizationId = null;
      if (deletedSet.has(state.selectedPhraseId)) state.selectedPhraseId = null;
      applyServerState(res.state);
      const count = res.deleted_ids?.length || 1;
      showToast(`Deleted ${count} node(s) — press Ctrl+Z to undo`);
      return true;
    } catch (err) {
      showToast(`Delete failed: ${err.message}`, 4500);
      return false;
    }
  }

  async function refreshAllStaleNodes() {
    await flushAllPendingSaves();
    const btn = document.getElementById("btnRefreshAllStale");
    if (btn) {
      btn.disabled = true;
      btn.textContent = "⏳ Refreshing Active…";
    }
    showToast("Refreshing ACTIVE stale nodes in topological order (skipping unused takes)…", 6000);
    try {
      const res = await api("POST", "/api/commands/recompute-all", { active_only: true });
      applyServerState(res.state);
      const nRef = res.refreshed_ids?.length || 0;
      showToast(nRef ? `Refreshed ${nRef} active stale node(s)!` : "No active stale nodes to refresh");
    } catch (err) {
      showToast(`Refresh failed: ${err.message}`, 5000);
      renderProvenanceGraph();
    }
  }

  async function pruneUnusedTakes() {
    await flushAllPendingSaves();
    try {
      const res = await api("POST", "/api/commands/prune-unused", {});
      applyServerState(res.state);
      const n = res.pruned_ids?.length || 0;
      showToast(n ? `Pruned ${n} unused take(s) — Ctrl+Z to undo` : "No unused takes to prune");
    } catch (err) {
      showToast(`Prune failed: ${err.message}`, 4500);
    }
  }

  function wireEvents() {
    document.querySelectorAll(".lens-btn").forEach((btn) => {
      btn.addEventListener("click", () => switchLens(btn.dataset.lens));
    });

    document.getElementById("tagBpmInput").addEventListener("change", async (e) => {
      const bpmNode = getTagNode("project.bpm");
      if (!bpmNode || bpmNode.is_immutable) return;
      const raw = Number(e.target.value);
      if (!Number.isFinite(raw) || raw < 30 || raw > 260) {
        showToast("BPM must be between 30 and 260 (ignoring invalid value)", 4000);
        e.target.value = bpmNode.payload.value;
        return;
      }
      const p = structuredClone(bpmNode.payload);
      p.value = String(raw);
      scheduleNodeSave(bpmNode.id, p, 80);
    });

    document.getElementById("prBarsInput").addEventListener("change", (e) => {
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase || phrase.is_immutable) return;
      const bars = Math.max(1, Math.min(32, Math.round(Number(e.target.value || 4))));
      e.target.value = String(bars);
      phrase.payload.length_bars = String(bars);
      drawPianoRoll();
      scheduleNodeSave(phrase.id, phrase.payload, 100);
    });
    document.getElementById("prSnapSelect").addEventListener("change", (e) => {
      state.pianoRoll.snapBeats = Number(e.target.value || 0.5);
      drawPianoRoll();
    });
    document.getElementById("prZoomSlider").addEventListener("input", (e) => {
      state.pianoRoll.beatWidth = Number(e.target.value || 52);
      drawPianoRoll();
    });

    document.getElementById("btnUndo").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const res = await api("POST", "/api/undo", {});
      applyServerState(res.state);
    });
    document.getElementById("btnRedo").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const res = await api("POST", "/api/redo", {});
      applyServerState(res.state);
    });

    document.getElementById("btnPlayMix").addEventListener("click", () => audioMixer.playAllChannels());
    document.getElementById("btnStopMix").addEventListener("click", () => audioMixer.stop());

    document.getElementById("composerPhraseSelect").addEventListener("change", async (e) => {
      await flushAllPendingSaves();
      selectEntity(e.target.value);
      renderComposerControls();
    });
    const commitComposerPhraseRename = async () => {
      const phrase = getNode(state.selectedPhraseId);
      const inp = document.getElementById("composerPhraseNameInput");
      if (!phrase || !inp) return;
      const newName = inp.value.trim();
      const curName = phraseDisplayName(phrase);
      if (!newName) {
        inp.value = curName;
        showToast("Phrase name cannot be empty");
        return;
      }
      if (newName === curName) return;
      try {
        await flushAllPendingSaves();
        const res = await api("PATCH", `/api/nodes/${encodeURIComponent(phrase.id)}/name`, { name: newName });
        applyServerState(res.state);
        showToast(`Renamed phrase to "${newName}"`);
      } catch (err) {
        inp.value = curName;
        showToast(err.message, 4500);
      }
    };
    document.getElementById("composerPhraseNameInput").addEventListener("change", commitComposerPhraseRename);
    document.getElementById("composerPhraseNameInput").addEventListener("keydown", (e) => {
      if (e.key === "Enter") {
        e.preventDefault();
        e.target.blur();
      }
    });
    document.getElementById("btnDeletePhrase").addEventListener("click", async () => {
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase) return;
      await deleteSelectedGraphNode(phrase, { confirmCascade: true });
    });

    const togglePhraseRendersDrawer = () => {
      state.phraseRendersOpen = !state.phraseRendersOpen;
      persistSelectionState();
      renderPhraseRendersDrawer();
      if (state.phraseRendersOpen) scrollSelectedIntoViewForLens("composer");
    };
    const toggleBarEl = document.getElementById("phraseRendersToggleBar");
    toggleBarEl.addEventListener("click", () => {
      toggleBarEl.blur();
      togglePhraseRendersDrawer();
    });
    toggleBarEl.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") {
        e.preventDefault();
        e.stopPropagation();
        togglePhraseRendersDrawer();
      }
    });

    document.getElementById("composerVoiceSelect").addEventListener("change", (e) => {
      selectEntity(e.target.value);
      renderComposerControls();
    });
    document.getElementById("composerLyrics").addEventListener("input", (e) => {
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase || phrase.is_immutable) return;
      const lyrNode = phrase.payload.lyrics_node_id ? getNode(phrase.payload.lyrics_node_id) : null;
      if (lyrNode && lyrNode.is_editable) {
        lyrNode.payload.value = e.target.value;
        updateFinnishAlignment(phrase);
        scheduleNodeSave(lyrNode.id, lyrNode.payload, 220);
      } else {
        phrase.payload.lyrics_text = e.target.value;
        updateFinnishAlignment(phrase);
        scheduleNodeSave(phrase.id, phrase.payload, 220);
      }
    });

    document.getElementById("btnNameLyrics").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const phrase = getNode(state.selectedPhraseId);
      if (!phrase) return;
      let lyrId = phrase.payload.lyrics_node_id;
      if (!lyrId || !getNode(lyrId)) {
        // Lazily promote inline lyrics_text into a `text` node attached to this phrase
        const created = await api("POST", "/api/nodes", {
          kind: "text",
          name: "",
          label: `${phraseDisplayName(phrase)} Lyrics`,
          payload: { value: phrase.payload.lyrics_text || "", language: phrase.payload.language || "fi", role: "lyrics" },
        });
        lyrId = created.node.id;
        const p = structuredClone(phrase.payload);
        p.lyrics_node_id = lyrId;
        p.lyrics_text = "";
        const upd = await api("PUT", `/api/nodes/${encodeURIComponent(phrase.id)}`, { payload: p });
        applyServerState(upd.state);
      }
      await promptRenameNode(lyrId, "Mikä tämä sanoitus on? (esim. Kertosäe 1)");
    });

    document.getElementById("lyricsSharedPicker").addEventListener("change", async (e) => {
      const lyrId = e.target.value;
      const phrase = getNode(state.selectedPhraseId);
      if (!lyrId || !phrase || phrase.is_immutable) return;
      await flushAllPendingSaves();
      const p = structuredClone(phrase.payload);
      p.lyrics_node_id = lyrId;
      p.lyrics_text = "";
      const upd = await api("PUT", `/api/nodes/${encodeURIComponent(phrase.id)}`, { payload: p });
      applyServerState(upd.state);
      showToast(`Linked phrase to shared lyrics: ${getNode(lyrId)?.name || lyrId}`);
    });

    document.getElementById("btnNewPhrase").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const n = nodesByKind("phrase").length + 1;
      const lyr = await api("POST", "/api/nodes", {
        kind: "text",
        name: "",
        label: `Phrase ${n} Lyrics`,
        payload: { value: "", language: "fi", role: "lyrics" },
      });
      const res = await api("POST", "/api/nodes", {
        kind: "phrase",
        name: `Phrase ${n}`,
        label: `Phrase ${n}`,
        payload: { name: `Phrase ${n}`, length_bars: 4, notes: [], lyrics_text: "", lyrics_node_id: lyr.node.id, language: "fi" },
      });
      state.selectedPhraseId = res.node.id;
      state.selectedNodeId = res.node.id;
      state.selectedRealizationId = null;
      applyServerState(res.state);
    });
    document.getElementById("btnDetectKey").addEventListener("click", async () => {
      await flushAllPendingSaves();
      if (!state.selectedPhraseId) return;
      try {
        const res = await api("POST", "/api/commands/detect-key", {
          phrase_id: state.selectedPhraseId,
          bind_project_key: true,
        });
        applyServerState(res.state);
        showToast(`Detected ${res.key} (in-scale ${Math.round(Number(res.in_scale_ratio) * 100)}%) → bound #project.key`);
      } catch (err) {
        showToast(err.message, 4000);
      }
    });
    document.getElementById("btnComposerThaw").addEventListener("click", async () => {
      if (!state.selectedPhraseId) return;
      const res = await api("POST", `/api/nodes/${encodeURIComponent(state.selectedPhraseId)}/thaw`, {});
      state.selectedPhraseId = res.node.id;
      state.selectedNodeId = res.node.id;
      state.selectedRealizationId = null;
      applyServerState(res.state);
      showToast(`Thawed editable phrase: ${res.node.id}`);
    });

    document.getElementById("btnRollSeed").addEventListener("click", () => {
      const nextSeed = Math.floor(1 + Math.random() * 99999);
      const inp = document.getElementById("composerSeed");
      if (inp) inp.value = String(nextSeed);
      showToast(`Next render seed: ${nextSeed} (existing takes stay FRESH)`);
    });

    document.getElementById("btnPlayMelody").addEventListener("click", toggleComposerMelody);
    document.getElementById("btnPreviewGuide").addEventListener("click", () => runRender("guide_synth"));
    document.getElementById("btnRenderAceStep").addEventListener("click", () => runRender(primaryEngineForVoice(getNode(state.selectedVoiceId))));

    document.getElementById("btnNewInstrumentVoice").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const n = nodesByKind("voice").length + 1;
      const res = await api("POST", "/api/commands/create-voice", {
        name: `Instrument ${n}`,
        role: "instrument",
        engine_id: "acestep",
        model_ref: "stage2_xl_super",
      });
      state.selectedVoiceId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      showToast(`Created instrument: ${res.node.name}`);
    });
    document.getElementById("btnNewVocalVoice").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const n = nodesByKind("voice").length + 1;
      const res = await api("POST", "/api/commands/create-voice", {
        name: `Finnish Vocal ${n}`,
        role: "vocal",
        engine_id: "acestep",
        model_ref: "stage5_fi_vocal_xl",
      });
      state.selectedVoiceId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      showToast(`Created vocal: ${res.node.name}`);
    });

    document.getElementById("tracksActiveSelect").addEventListener("change", async (e) => {
      await flushAllPendingSaves();
      selectEntity(e.target.value);
      renderTracksLens();
    });
    document.getElementById("btnToggleTrackActive").addEventListener("click", async () => {
      const tr = getNode(state.selectedTrackId);
      if (!tr) return;
      await api("PATCH", `/api/nodes/${encodeURIComponent(tr.id)}/metadata`, { active: !Boolean(tr.metadata?.active) });
      await refreshState();
    });
    document.getElementById("btnNewTrack").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const n = nodesByKind("track").length + 1;
      const tName = window.prompt("New Track name (e.g. Chorus, Verse A, Main Song):", `Track ${n}`);
      if (!tName) return;
      const res = await api("POST", "/api/nodes", {
        kind: "track",
        name: tName.trim(),
        label: `Track: ${tName.trim()}`,
        payload: {
          name: tName.trim(),
          length_bars: 8,
          lanes: [{ lane_id: "lane_1", label: "Lane 1", default_channel: "piano" }],
          clips: [],
          automations: [],
        },
      });
      state.selectedTrackId = res.node.id;
      state.selectedNodeId = res.node.id;
      state.selectedLaneId = "lane_1";
      applyServerState(res.state);
      showToast(`Created ${tName.trim()}`);
    });
    document.getElementById("btnAddTrackLane").addEventListener("click", () => {
      const tr = getNode(state.selectedTrackId);
      if (!tr || tr.is_immutable) return;
      const lanes = ensureTrackLanes(tr);
      const idx = lanes.length + 1;
      const lid = `lane_${Date.now().toString(36)}_${idx}`;
      lanes.push({ lane_id: lid, label: `Lane ${idx}`, default_channel: "master" });
      state.selectedLaneId = lid;
      renderTracksLens();
      scheduleNodeSave(tr.id, tr.payload, 80);
    });
    document.getElementById("btnPlaySelectedTrack").addEventListener("click", () => {
      if (audioMixer.playing) {
        audioMixer.stop();
      } else {
        const mid = document.getElementById("tracksMixerSelect")?.value || "";
        audioMixer.playTrackAgainstMixer(getNode(state.selectedTrackId), mid ? getNode(mid) : null);
      }
    });
    document.getElementById("btnStopTracks").addEventListener("click", () => audioMixer.stop());
    document.getElementById("tracksMixerSelect").addEventListener("change", (e) => {
      if (e.target.value) state.selectedBoardId = e.target.value;
    });
    document.getElementById("btnRenderArrangement").addEventListener("click", () => {
      const mid = document.getElementById("tracksMixerSelect").value || null;
      renderTrackAgainstMixer(state.selectedTrackId, mid);
    });
    document.getElementById("btnBounceTrack").addEventListener("click", () => bounceSelectedTrack());
    document.getElementById("btnAddAutomation").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const tr = getNode(state.selectedTrackId);
      if (!tr) return;
      const channel = (document.getElementById("autoNewChannel").value || "master").trim().toLowerCase().replace(/\s+/g, "_");
      const param = document.getElementById("autoNewParam").value || "gain_db";
      const startBeat = Number(document.getElementById("autoNewBeat").value || 0);
      const durBeats = Math.max(0.5, Number(document.getElementById("autoNewDur").value || 4));
      const shape = document.getElementById("autoNewShape").value || "fade_in";
      const points = buildAutoPresetPoints(shape, durBeats);
      try {
        const res = await api("POST", "/api/commands/add-automation", {
          track_id: tr.id,
          channel,
          param,
          start_beat: startBeat,
          duration_beats: durBeats,
          points,
          lane_id: state.selectedLaneId,
        });
        applyServerState(res.state);
        showToast(`Added ${channel}.${param} automation (beat ${startBeat}–${startBeat + durBeats})`);
      } catch (err) {
        showToast(err.message, 5500);
      }
    });

    document.getElementById("btnRefreshAllStale").addEventListener("click", refreshAllStaleNodes);
    document.getElementById("btnPruneUnused").addEventListener("click", pruneUnusedTakes);

    document.getElementById("chkShowUnnamed").addEventListener("change", (e) => {
      state.showUnnamedNodes = e.target.checked;
      renderProvenanceGraph();
    });

    document.querySelectorAll("[data-create-kind]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const kind = btn.dataset.createKind;
        const defaults = {
          text: { name: "Lyrics / Text", label: "Lyrics / Text", payload: { value: "auto on punainen", language: "fi", role: "lyrics" } },
          decimal: { name: "Parameter", label: "Parameter", payload: { value: "0.82", unit: "scale" } },
          voice: { name: "Solo Strings (XL)", label: "New Voice", payload: { name: "Solo Strings (XL)", role: "instrument", caption: "solo expressive cello, clean studio recording, single instrument only", engine_id: "acestep", model_ref: "stage2_xl_super", default_params: {} } },
          phrase: { name: "New Idea", label: "New Phrase", payload: { name: "New Idea", length_bars: 4, notes: [], lyrics_text: "", language: "fi" } },
          track: { name: "Arrangement Track", label: "New Track", payload: { name: "Arrangement Track", length_bars: 8, lanes: [{ lane_id: "lane_1", label: "Lane 1", default_channel: "master" }], clips: [], automations: [] } },
          curve: { name: "Automation Curve", label: "Automation Curve", payload: { points: [{ beat: 0, value: -12 }, { beat: 4, value: 0 }], target_param: "gain_db", unit: "dB" } },
          fx_chain: { name: "Shared FX Chain", label: "Shared FX Chain", payload: { modules: [{ type: "hpf", enabled: true, freq_hz: 90 }, { type: "room", enabled: true, wet: 0.25, decay_sec: 1.5 }], preset: "" } },
          mix_board: { name: "Submix Board", label: "Submix Board", payload: { name: "Submix Board", channel_ids: [], sends: [] } },
        };
        const d = defaults[kind];
        const res = await api("POST", "/api/nodes", { kind, name: d.name, label: d.label, payload: d.payload });
        applyServerState(res.state);
        selectEntity(res.node.id);
        renderAll();
        showToast(`Created ${kind} node: ${res.node.id}`);
      });
    });

    document.getElementById("mixerBoardSelect").addEventListener("change", (e) => {
      selectEntity(e.target.value);
      renderMixer();
    });
    document.getElementById("mixerTrackSelect").addEventListener("change", (e) => {
      state.selectedTrackId = e.target.value;
      persistSelectionState();
      renderMixer();
    });
    document.getElementById("btnMixerRenderArrangement").addEventListener("click", () => {
      renderTrackAgainstMixer(state.selectedTrackId, state.selectedBoardId);
    });
    document.getElementById("btnNewBoard").addEventListener("click", async () => {
      const n = nodesByKind("mix_board").length + 1;
      const bName = window.prompt("New MixBoard name (e.g. Vocals Bus or Synthwave Mix B):", `MixBoard ${n}`);
      if (!bName) return;
      const res = await api("POST", "/api/nodes", {
        kind: "mix_board",
        name: bName.trim(),
        label: bName.trim(),
        payload: { name: bName.trim(), channel_ids: [], sends: [] },
      });
      state.selectedBoardId = res.node.id;
      state.selectedChannelId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
      showToast(`Created MixBoard: ${bName.trim()}`);
    });
    document.getElementById("btnAddChannel").addEventListener("click", async () => {
      const idx = nodesByKind("mix_channel").length + 1;
      const res = await api("POST", "/api/commands/create-channel", {
        board_id: state.selectedBoardId,
        name: `Channel ${idx}`,
      });
      state.selectedChannelId = res.node.id;
      state.selectedNodeId = res.node.id;
      applyServerState(res.state);
    });
    document.getElementById("btnNameFxChain").addEventListener("click", () => {
      const ch = getNode(state.selectedChannelId);
      if (ch?.payload?.fx_chain_node_id) {
        promptRenameNode(ch.payload.fx_chain_node_id, "Mikä tämä FX-ketju on?");
      } else {
        showToast("Channel has no linked fx_chain node yet.");
      }
    });
    document.getElementById("fxSharedPicker").addEventListener("change", (e) => {
      const fxId = e.target.value;
      const ch = getNode(state.selectedChannelId);
      if (!fxId || !ch) return;
      ch.payload.fx_chain_node_id = fxId;
      scheduleNodeSave(ch.id, ch.payload, 60);
      renderFxRack();
    });
    document.getElementById("fxPresetPicker").addEventListener("change", (e) => {
      const key = e.target.value;
      e.target.value = "";
      const ch = getNode(state.selectedChannelId);
      const presets = state.data?.fx_presets || {};
      if (!key || !ch || !presets[key]) return;
      const mods = structuredClone(presets[key]);
      const fxNode = ch.payload.fx_chain_node_id ? getNode(ch.payload.fx_chain_node_id) : null;
      if (fxNode) {
        fxNode.payload.modules = mods;
        fxNode.payload.preset = key;
        scheduleNodeSave(fxNode.id, fxNode.payload, 60);
      } else {
        ch.payload.fx = mods;
        scheduleNodeSave(ch.id, ch.payload, 60);
      }
      renderFxRack();
      showToast(`Loaded preset: ${key.replace(/_/g, " ")}`);
    });
    document.getElementById("fxAddModulePicker").addEventListener("change", (e) => {
      const mtype = e.target.value;
      e.target.value = "";
      const ch = getNode(state.selectedChannelId);
      const spec = FX_MODULE_SPECS[mtype];
      if (!mtype || !ch || !spec) return;
      const fxNode = ch.payload.fx_chain_node_id ? getNode(ch.payload.fx_chain_node_id) : null;
      if (fxNode) {
        fxNode.payload.modules.push(structuredClone(spec.defaults));
        scheduleNodeSave(fxNode.id, fxNode.payload, 60);
      } else {
        ch.payload.fx = [...(ch.payload.fx || []), structuredClone(spec.defaults)];
        scheduleNodeSave(ch.id, ch.payload, 60);
      }
      renderFxRack();
    });
    document.getElementById("btnRenderFxClip").addEventListener("click", async () => {
      await flushAllPendingSaves();
      const ch = getNode(state.selectedChannelId);
      const fxId = ch?.payload?.fx_chain_node_id;
      let srcId = ch?.payload?.source_node_id || ch?.payload?.placements?.[0]?.realization_id;
      if (!srcId && ch?.kind === "mix_channel") {
        const tr = getNode(state.selectedTrackId);
        const chKey = normChannelKey(ch.payload.channel_key || ch.payload.name);
        const hit = tr ? flattenTrackForPlayback(tr).clips.find((c) => c.channel === chKey) : null;
        if (hit) srcId = hit.realization_id;
      }
      if (!srcId || !fxId) {
        showToast("Route an AudioClip to this channel on the active Track first!");
        return;
      }
      showToast("Rendering FX chain onto AudioClip (preserving lead-in & reverb tail)…");
      try {
        const res = await api("POST", "/api/commands/apply-fx", {
          source_realization_id: srcId,
          fx_chain_id: fxId,
        });
        state.selectedRealizationId = res.node.id;
        state.selectedNodeId = res.node.id;
        applyServerState(res.state);
        showToast(`Rendered FX clip: ${res.node.id} (+${res.node.payload.tail_sec}s tail)`);
      } catch (err) {
        showToast(`FX render failed: ${err.message}`, 4500);
      }
    });

    window.addEventListener("keydown", (e) => {
      const inEditableField = ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName);
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "z") {
        if (inEditableField) return;
        e.preventDefault();
        if (e.shiftKey) document.getElementById("btnRedo").click();
        else document.getElementById("btnUndo").click();
      } else if (!inEditableField) {
        if (e.code === "Space") {
          e.preventDefault();
          if (state.activeLens === "composer") {
            toggleComposerMelody();
          } else if (state.activeLens === "tracks") {
            if (audioMixer.playing) {
              audioMixer.stop();
            } else {
              const mid = document.getElementById("tracksMixerSelect")?.value || "";
              audioMixer.playTrackAgainstMixer(getNode(state.selectedTrackId), mid ? getNode(mid) : null);
            }
          } else {
            if (audioMixer.playing) audioMixer.stop();
            else audioMixer.playAllChannels();
          }
          return;
        }
        if ((e.key === "Delete" || e.key === "Backspace") && state.activeLens === "composer" && state.pianoRoll.selectedNoteIdx >= 0) {
          const phrase = getNode(state.selectedPhraseId);
          if (phrase && !phrase.is_immutable) {
            e.preventDefault();
            phrase.payload.notes.splice(state.pianoRoll.selectedNoteIdx, 1);
            state.pianoRoll.selectedNoteIdx = -1;
            drawPianoRoll();
            updateFinnishAlignment(phrase);
            scheduleNodeSave(phrase.id, phrase.payload, 80);
            return;
          }
        }
        if ((e.key === "Delete" || e.key === "Backspace") && state.activeLens === "graph" && state.selectedNodeId) {
          e.preventDefault();
          const sel = getNode(state.selectedNodeId);
          if (sel) deleteSelectedGraphNode(sel);
          return;
        }
        if (e.key === "1") switchLens("composer");
        if (e.key === "2") switchLens("voices");
        if (e.key === "3") switchLens("tracks");
        if (e.key === "4") switchLens("mixer");
        if (e.key === "5") switchLens("graph");
      }
    });

    // BUG-012 fix: track active slider/fader drags globally so debounced autosaves never destroy the control mid-drag
    const beginControlDrag = (e) => {
      if (e.target?.tagName === "INPUT" && e.target.type === "range") {
        state.isDraggingControl = true;
      }
    };
    const endControlDrag = () => {
      if (!state.isDraggingControl) return;
      state.isDraggingControl = false;
      if (state.deferredRenderAfterDrag) {
        state.deferredRenderAfterDrag = false;
        // Wait for any trailing debounced save to finish before syncing DOM cleanly
        setTimeout(() => {
          if (!state.isDraggingControl && state.pendingSaves.size === 0) {
            renderAll({ preserveFocus: true });
          }
        }, 180);
      }
    };
    document.addEventListener("pointerdown", beginControlDrag, true);
    document.addEventListener("mousedown", beginControlDrag, true);
    window.addEventListener("pointerup", endControlDrag);
    window.addEventListener("mouseup", endControlDrag);
    window.addEventListener("pointercancel", endControlDrag);

    // Global 1-click handler for EVERY clickable `↻ STALE` badge across all lenses
    document.addEventListener("click", (e) => {
      const staleBtn = e.target.closest?.("[data-refresh-stale]");
      if (!staleBtn) return;
      e.preventDefault();
      e.stopPropagation();
      refreshStaleNodeById(staleBtn.dataset.refreshStale, staleBtn);
    });

    setupPianoRollEvents();
    setupTrackClipDragEvents();
    setupGraphDragEvents();
  }

  wireEvents();
  refreshState().catch((err) => showToast(`Init error: ${err.message}`, 5000));
})();
