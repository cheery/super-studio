#!/usr/bin/env node
/**
 * Zero-dependency V8 WebAssembly Audio Renderer for Super Studio (`WRK-014` / `SPEC-013`).
 *
 * Executes any Gestate-compatible `.wasm` synth module (`render_block(state, out, want, slots)`)
 * using V8's built-in `WebAssembly.Instance` — identical math & ABI to browser `AudioWorklet`.
 *
 * Modes:
 *   Single-shot: node engine/wasm_worker.mjs /path/to/job.json
 *   Persistent:  node engine/wasm_worker.mjs --serve   (NDJSON stdin -> stdout)
 */
import fs from "node:fs";
import readline from "node:readline";
import { performance } from "node:perf_hooks";

const MAX_MEMORY_BYTES = 32 * 1024 * 1024;    // 32 MB safety cap per WASM instance
const MAX_SYNTH_FRAMES = 48000 * 600;         // 10-minute safety cap per synth clip
const MAX_AUDIO_FX_FRAMES = 48000 * 1200;     // 20-minute safety cap for full-song mixer/send FX buses (`BUG-065`)
const CLAMP_LIMIT = 4.0;

const HOST_MATH = {
  exp: Math.exp,
  log: Math.log,
  sin: Math.sin,
  cos: Math.cos,
  pow: Math.pow,
  fmax: Math.max,
  fmin: Math.min,
  floor: Math.floor,
  sqrt: Math.sqrt,
};

// Warm compiled WebAssembly.Module cache keyed by `${wasm_path}:${mtimeMs}:${size}`
const moduleCache = new Map();

function loadCompiledModule(wasmPath) {
  const st = fs.statSync(wasmPath);
  const key = `${wasmPath}:${st.mtimeMs}:${st.size}`;
  const hit = moduleCache.get(key);
  if (hit) return { mod: hit, warmHit: true };
  const bytes = fs.readFileSync(wasmPath);
  const mod = new WebAssembly.Module(bytes);
  for (const imp of WebAssembly.Module.imports(mod)) {
    if (imp.module !== "env" || !(imp.name in HOST_MATH)) {
      throw new Error(`Unsafe WASM import '${imp.module}.${imp.name}' rejected by sandbox`);
    }
  }
  moduleCache.set(key, mod);
  return { mod, warmHit: false };
}

function writeSlot(f64, i64, base, slot, value, slotType) {
  if (slotType === "Int") {
    i64[base + slot] = BigInt(Math.round(value));
  } else {
    f64[base + slot] = Number(value);
  }
}

function writeStereoWavPcm16(outputPath, stereoInterleaved, sampleRate) {
  const numChannels = 2;
  const bitsPerSample = 16;
  const blockAlign = numChannels * (bitsPerSample / 8);
  const byteRate = sampleRate * blockAlign;
  const numSamples = stereoInterleaved.length;
  const dataBytes = numSamples * 2;
  const header = Buffer.alloc(44);
  header.write("RIFF", 0);
  header.writeUInt32LE(36 + dataBytes, 4);
  header.write("WAVE", 8);
  header.write("fmt ", 12);
  header.writeUInt32LE(16, 16);
  header.writeUInt16LE(1, 20); // PCM (universal stdlib wave + soundfile compatibility)
  header.writeUInt16LE(numChannels, 22);
  header.writeUInt32LE(sampleRate, 24);
  header.writeUInt32LE(byteRate, 28);
  header.writeUInt16LE(blockAlign, 32);
  header.writeUInt16LE(bitsPerSample, 34);
  header.write("data", 36);
  header.writeUInt32LE(dataBytes, 40);

  const payload = Buffer.allocUnsafe(dataBytes);
  for (let i = 0; i < numSamples; i++) {
    const clamped = Math.max(-1.0, Math.min(1.0, stereoInterleaved[i]));
    const s16 = clamped < 0 ? Math.round(clamped * 32768) : Math.round(clamped * 32767);
    payload.writeInt16LE(Math.max(-32768, Math.min(32767, s16)), i * 2);
  }
  fs.writeFileSync(outputPath, Buffer.concat([header, payload]));
}

function _runAudioFxStage(stage, inStereo, inFrames, totalFrames) {
  const wasmPath = String(stage.wasm_path);
  const inChannels = Number(stage.in_channels || 2) === 1 ? 1 : 2;
  const outChannels = Number(stage.out_channels || 2) === 2 ? 2 : 1;
  const inLSlot = Number(stage.in_l_slot ?? 0) | 0;
  const inRSlot = Number(stage.in_r_slot ?? (inChannels === 2 ? 1 : -1)) | 0;
  const stateBytes = Math.max(0, Number(stage.state_bytes || 4096) | 0);
  const slotCount = Math.max(1, Number(stage.slot_count || 1) | 0);
  const slotTypes = Array.isArray(stage.slot_types) ? stage.slot_types : new Array(slotCount).fill("Float");

  const { mod, warmHit } = loadCompiledModule(wasmPath);
  const inst = new WebAssembly.Instance(mod, { env: HOST_MATH });
  const ex = inst.exports;
  if (typeof ex.render_block !== "function" || !ex.memory) {
    throw new Error("WASM FX module must export `render_block` and `memory`");
  }

  const heapBase =
    ex.__heap_base !== undefined
      ? typeof ex.__heap_base === "number"
        ? ex.__heap_base
        : Number(ex.__heap_base.value)
      : 65536;

  const statePtr = (heapBase + 7) & ~7;
  const outPtr = (statePtr + stateBytes + 7) & ~7;
  const slotsPtr = (outPtr + 8 * outChannels + 7) & ~7;
  const needBytes = slotsPtr + 8 * slotCount + 32;

  if (needBytes > MAX_MEMORY_BYTES) {
    throw new Error(`WASM FX required memory (${needBytes} B) exceeds 32 MB safety cap`);
  }
  while (ex.memory.buffer.byteLength < needBytes) {
    const nextBytes = ex.memory.buffer.byteLength + 65536;
    if (nextBytes > MAX_MEMORY_BYTES) {
      throw new Error("WASM FX memory growth exceeded 32 MB safety cap");
    }
    ex.memory.grow(1);
  }

  new Uint8Array(ex.memory.buffer, statePtr, stateBytes).fill(0);
  new Uint8Array(ex.memory.buffer, slotsPtr, 8 * slotCount).fill(0);

  const f64 = new Float64Array(ex.memory.buffer);
  const i64 = new BigInt64Array(ex.memory.buffer);
  const base = slotsPtr >> 3;
  const initSlots = Array.isArray(stage.init_slots) ? stage.init_slots : [];
  for (let s = 0; s < Math.min(slotCount, initSlots.length); s++) {
    writeSlot(f64, i64, base, s, initSlots[s], slotTypes[s] || "Float");
  }

  const outBase = outPtr >> 3;
  const outBaseR = outBase + 1;
  const outStereo = new Float32Array(totalFrames * 2);
  const renderBlock = ex.render_block;
  const ONE = 1n;
  const slotL = base + inLSlot;
  const slotR = base + inRSlot;
  const hasStereoIn = inChannels === 2 && inRSlot >= 0 && inRSlot < slotCount;
  const stereoOut = outChannels === 2;
  const slotChanges = Array.isArray(stage.slot_changes) ? stage.slot_changes : [];
  let scIdx = 0;

  let nonFiniteCount = 0;
  let peakAbs = 0.0;
  const limitPos = CLAMP_LIMIT;
  const limitNeg = -CLAMP_LIMIT;

  for (let i = 0; i < totalFrames; i++) {
    while (scIdx < slotChanges.length && slotChanges[scIdx][0] <= i) {
      const sc = slotChanges[scIdx++];
      const sIdx = sc[1] | 0;
      if (sIdx >= 0 && sIdx < slotCount) {
        writeSlot(f64, i64, base, sIdx, sc[2], slotTypes[sIdx] || "Float");
      }
    }
    let inL = 0.0;
    let inR = 0.0;
    if (i < inFrames) {
      const i2 = i << 1;
      inL = inStereo[i2];
      inR = inStereo[i2 + 1];
    }
    // Tiny -480 dBFS alternating anti-denormal dither prevents x86 IEEE-754 subnormal traps
    // in IIR/allpass/reverb feedback delay loops during silent passages (10x speedup, `BUG-054`).
    const dn = (i & 1) !== 0 ? 1e-24 : -1e-24;
    if (hasStereoIn) {
      f64[slotL] = inL + dn;
      f64[slotR] = inR - dn;
    } else {
      f64[slotL] = 0.5 * (inL + inR) + dn;
    }

    renderBlock(statePtr, outPtr, ONE, slotsPtr);

    let l = f64[outBase];
    let r = stereoOut ? f64[outBaseR] : l;
    if (!(l <= limitPos && l >= limitNeg)) {
      l = l !== l ? 0.0 : l > limitPos ? limitPos : limitNeg;
      nonFiniteCount++;
    }
    if (!(r <= limitPos && r >= limitNeg)) {
      r = r !== r ? 0.0 : r > limitPos ? limitPos : limitNeg;
      nonFiniteCount++;
    }
    const al = l < 0 ? -l : l;
    const ar = r < 0 ? -r : r;
    if (al > peakAbs) peakAbs = al;
    if (ar > peakAbs) peakAbs = ar;
    const o2 = i << 1;
    outStereo[o2] = l;
    outStereo[o2 + 1] = r;
  }

  return { outStereo, peakAbs, nonFiniteCount, warmHit };
}

function executeAudioFxJob(job) {
  const t0 = performance.now();
  const inputPcmPath = String(job.input_pcm_path);
  const outputPcmPath = String(job.output_pcm_path);
  const sampleRate = Math.max(8000, Number(job.sample_rate || 48000) | 0);
  const tailFrames = Math.max(0, Number(job.tail_frames || 0) | 0);

  const rawIn = fs.readFileSync(inputPcmPath);
  let inStereo;
  if ((rawIn.byteOffset & 3) === 0 && (rawIn.byteLength & 3) === 0) {
    inStereo = new Float32Array(rawIn.buffer, rawIn.byteOffset, rawIn.byteLength >> 2);
  } else {
    const inAligned = Buffer.allocUnsafe(rawIn.byteLength);
    rawIn.copy(inAligned);
    inStereo = new Float32Array(inAligned.buffer, inAligned.byteOffset, inAligned.byteLength >> 2);
  }
  const inFrames = inStereo.length >> 1;
  const totalFrames = inFrames + tailFrames;
  if (totalFrames > MAX_AUDIO_FX_FRAMES) {
    throw new Error(`audio_fx total_frames=${totalFrames} exceeds 20-minute safety cap (${MAX_AUDIO_FX_FRAMES})`);
  }

  const stages = Array.isArray(job.chain) && job.chain.length > 0 ? job.chain : [job];
  let curBuf = inStereo;
  let curInFrames = inFrames;
  let totalNonFinite = 0;
  let peakAbs = 0.0;
  let allWarm = true;

  for (let si = 0; si < stages.length; si++) {
    const res = _runAudioFxStage(stages[si], curBuf, curInFrames, totalFrames);
    curBuf = res.outStereo;
    curInFrames = totalFrames;
    totalNonFinite += res.nonFiniteCount;
    peakAbs = res.peakAbs;
    allWarm = allWarm && res.warmHit;
  }

  // Gentle 10 ms tail fade-out if tail was appended
  if (tailFrames > 0) {
    const fadeN = Math.min(Math.round(0.010 * sampleRate), Math.floor(totalFrames / 4));
    if (fadeN > 1) {
      for (let i = 0; i < fadeN; i++) {
        const g = (fadeN - 1 - i) / (fadeN - 1);
        const o2 = (totalFrames - fadeN + i) << 1;
        curBuf[o2] *= g;
        curBuf[o2 + 1] *= g;
      }
    }
  }

  fs.writeFileSync(outputPcmPath, Buffer.from(curBuf.buffer, curBuf.byteOffset, curBuf.byteLength));
  const renderMs = performance.now() - t0;
  return {
    ok: true,
    output_pcm_path: outputPcmPath,
    sample_rate: sampleRate,
    in_frames: inFrames,
    total_frames: totalFrames,
    peak_abs: Number(peakAbs.toFixed(5)),
    wasm_nonfinite_samples: totalNonFinite,
    render_ms: Number(renderMs.toFixed(2)),
    warm_hit: allWarm,
  };
}

function executeJob(job) {
  if (job && String(job.mode || "") === "audio_fx") {
    return executeAudioFxJob(job);
  }
  const t0 = performance.now();
  const wasmPath = String(job.wasm_path);
  const outputPath = job.output_path ? String(job.output_path) : "";
  const outputPcmPath = job.output_pcm_path ? String(job.output_pcm_path) : "";
  const sampleRate = Math.max(8000, Number(job.sample_rate || 48000) | 0);
  const channels = Number(job.channels || 1) === 2 ? 2 : 1;
  const stateBytes = Math.max(0, Number(job.state_bytes || 4096) | 0);
  const slotCount = Math.max(1, Number(job.slot_count || 1) | 0);
  const blockFrames = Math.max(16, Math.min(1024, Number(job.block_frames || 64) | 0));
  const totalFrames = Math.max(1, Number(job.total_frames || 0) | 0);
  const slotTypes = Array.isArray(job.slot_types) ? job.slot_types : new Array(slotCount).fill("Float");
  const mode = String(job.mode || "monophonic");

  if (totalFrames > MAX_SYNTH_FRAMES) {
    throw new Error(`total_frames=${totalFrames} exceeds 10-minute safety cap (${MAX_SYNTH_FRAMES})`);
  }

  const { mod, warmHit } = loadCompiledModule(wasmPath);
  const inst = new WebAssembly.Instance(mod, { env: HOST_MATH });
  const ex = inst.exports;
  if (typeof ex.render_block !== "function" || !ex.memory) {
    throw new Error("WASM module must export `render_block` and `memory`");
  }

  const heapBase =
    ex.__heap_base !== undefined
      ? typeof ex.__heap_base === "number"
        ? ex.__heap_base
        : Number(ex.__heap_base.value)
      : 65536;

  // Align pointers to 8 bytes (required for Float64Array / BigInt64Array views)
  const statePtr = (heapBase + 7) & ~7;
  const outPtr = (statePtr + stateBytes + 7) & ~7;
  const slotsPtr = (outPtr + 8 * blockFrames * channels + 7) & ~7;
  const needBytes = slotsPtr + 8 * slotCount + 32;

  if (needBytes > MAX_MEMORY_BYTES) {
    throw new Error(`WASM required memory (${needBytes} B) exceeds 32 MB safety cap`);
  }
  while (ex.memory.buffer.byteLength < needBytes) {
    const nextBytes = ex.memory.buffer.byteLength + 65536;
    if (nextBytes > MAX_MEMORY_BYTES) {
      throw new Error("WASM memory growth exceeded 32 MB safety cap");
    }
    ex.memory.grow(1);
  }

  // Zero state & initial slots
  new Uint8Array(ex.memory.buffer, statePtr, stateBytes).fill(0);
  new Uint8Array(ex.memory.buffer, slotsPtr, 8 * slotCount).fill(0);

  // Initialize static/default slots
  const initSlots = Array.isArray(job.init_slots) ? job.init_slots : [];
  {
    const f64 = new Float64Array(ex.memory.buffer);
    const i64 = new BigInt64Array(ex.memory.buffer);
    const base = slotsPtr >> 3;
    for (let s = 0; s < Math.min(slotCount, initSlots.length); s++) {
      writeSlot(f64, i64, base, s, initSlots[s], slotTypes[s] || "Float");
    }
  }

  // Load optional binary f64 slot frames for monophonic continuous gesture rendering
  let slotFramesF64 = null;
  let numSlotBlocks = 0;
  if (job.slot_frames_path) {
    const raw = fs.readFileSync(String(job.slot_frames_path));
    const aligned = Buffer.allocUnsafe(raw.byteLength);
    raw.copy(aligned);
    slotFramesF64 = new Float64Array(aligned.buffer, aligned.byteOffset, aligned.byteLength / 8);
    numSlotBlocks = Math.floor(slotFramesF64.length / slotCount);
  } else if (Array.isArray(job.slot_frames)) {
    numSlotBlocks = job.slot_frames.length;
    slotFramesF64 = new Float64Array(numSlotBlocks * slotCount);
    for (let b = 0; b < numSlotBlocks; b++) {
      const row = job.slot_frames[b];
      for (let s = 0; s < slotCount; s++) {
        slotFramesF64[b * slotCount + s] = Number(row[s] || 0);
      }
    }
  }

  const slotChanges = Array.isArray(job.slot_changes) ? job.slot_changes : [];
  let changeIdx = 0;

  // Render stereo interleaved f32 output
  const outStereo = new Float32Array(totalFrames * 2);
  let nonFiniteCount = 0;
  let peakAbs = 0.0;
  let done = 0;
  let blockIdx = 0;
  let mem = ex.memory.buffer;
  let f64 = new Float64Array(mem);
  let i64 = new BigInt64Array(mem);
  const base = slotsPtr >> 3;
  const outBase = outPtr >> 3;

  while (done < totalFrames) {
    const want = Math.min(blockFrames, totalFrames - done);
    if (ex.memory.buffer !== mem) {
      mem = ex.memory.buffer;
      f64 = new Float64Array(mem);
      i64 = new BigInt64Array(mem);
    }

    if (mode === "monophonic" && slotFramesF64 && numSlotBlocks > 0) {
      const bi = Math.min(blockIdx, numSlotBlocks - 1);
      const off = bi * slotCount;
      for (let s = 0; s < slotCount; s++) {
        writeSlot(f64, i64, base, s, slotFramesF64[off + s], slotTypes[s] || "Float");
      }
    }

    while (changeIdx < slotChanges.length && Number(slotChanges[changeIdx][0]) <= done) {
      const [, slot, val] = slotChanges[changeIdx++];
      if (slot >= 0 && slot < slotCount) {
        writeSlot(f64, i64, base, slot, val, slotTypes[slot] || "Float");
      }
    }

    ex.render_block(statePtr, outPtr, BigInt(want), slotsPtr);

    if (ex.memory.buffer !== mem) {
      mem = ex.memory.buffer;
      f64 = new Float64Array(mem);
      i64 = new BigInt64Array(mem);
    }
    if (channels === 1) {
      for (let i = 0; i < want; i++) {
        let v = f64[outBase + i];
        if (!Number.isFinite(v)) {
          v = 0.0;
          nonFiniteCount++;
        } else if (v > CLAMP_LIMIT) {
          v = CLAMP_LIMIT;
          nonFiniteCount++;
        } else if (v < -CLAMP_LIMIT) {
          v = -CLAMP_LIMIT;
          nonFiniteCount++;
        }
        const a = Math.abs(v);
        if (a > peakAbs) peakAbs = a;
        const idx = (done + i) * 2;
        outStereo[idx] = v;
        outStereo[idx + 1] = v;
      }
    } else {
      for (let i = 0; i < want; i++) {
        let l = f64[outBase + i * 2];
        let r = f64[outBase + i * 2 + 1];
        if (!Number.isFinite(l)) {
          l = 0.0;
          nonFiniteCount++;
        } else if (l > CLAMP_LIMIT || l < -CLAMP_LIMIT) {
          l = Math.max(-CLAMP_LIMIT, Math.min(CLAMP_LIMIT, l));
          nonFiniteCount++;
        }
        if (!Number.isFinite(r)) {
          r = 0.0;
          nonFiniteCount++;
        } else if (r > CLAMP_LIMIT || r < -CLAMP_LIMIT) {
          r = Math.max(-CLAMP_LIMIT, Math.min(CLAMP_LIMIT, r));
          nonFiniteCount++;
        }
        const a = Math.max(Math.abs(l), Math.abs(r));
        if (a > peakAbs) peakAbs = a;
        const idx = (done + i) * 2;
        outStereo[idx] = l;
        outStereo[idx + 1] = r;
      }
    }

    done += want;
    blockIdx++;
  }

  // Gentle 15 ms tail fade-out to guarantee click-free clip ends
  const fadeFrames = Math.min(Math.round(0.015 * sampleRate), Math.floor(totalFrames / 4));
  if (fadeFrames > 1) {
    for (let i = 0; i < fadeFrames; i++) {
      const g = (fadeFrames - 1 - i) / (fadeFrames - 1);
      const idx = (totalFrames - fadeFrames + i) * 2;
      outStereo[idx] *= g;
      outStereo[idx + 1] *= g;
    }
  }

  // Gentle peak safety guard if raw WASM output exceeded 0.98
  if (peakAbs > 0.98) {
    const sc = 0.98 / peakAbs;
    for (let i = 0; i < outStereo.length; i++) outStereo[i] *= sc;
  }

  if (outputPcmPath) {
    fs.writeFileSync(outputPcmPath, Buffer.from(outStereo.buffer, outStereo.byteOffset, outStereo.byteLength));
  } else {
    writeStereoWavPcm16(outputPath, outStereo, sampleRate);
  }
  const renderMs = performance.now() - t0;
  return {
    ok: true,
    output_path: outputPath,
    output_pcm_path: outputPcmPath,
    sample_rate: sampleRate,
    total_frames: totalFrames,
    peak_abs: Number(peakAbs.toFixed(5)),
    wasm_nonfinite_samples: nonFiniteCount,
    render_ms: Number(renderMs.toFixed(2)),
    warm_hit: warmHit,
  };
}

async function main() {
  const args = process.argv.slice(2);
  if (args[0] === "--serve") {
    const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
    for await (const line of rl) {
      const trimmed = line.trim();
      if (!trimmed) continue;
      try {
        const job = JSON.parse(trimmed);
        if (job && job.cmd === "quit") {
          process.stdout.write(JSON.stringify({ ok: true, quit: true }) + "\n");
          rl.close();
          break;
        }
        const res = executeJob(job);
        process.stdout.write(JSON.stringify(res) + "\n");
      } catch (err) {
        process.stdout.write(
          JSON.stringify({ ok: false, error: err && err.message ? err.message : String(err) }) + "\n"
        );
      }
    }
    return;
  }

  if (args.length < 1) {
    process.stderr.write("Usage: wasm_worker.mjs <job.json> | --serve\n");
    process.exit(2);
  }
  const job = JSON.parse(fs.readFileSync(args[0], "utf8"));
  const res = executeJob(job);
  process.stdout.write(JSON.stringify(res) + "\n");
}

main().catch((err) => {
  process.stderr.write((err && err.stack ? err.stack : String(err)) + "\n");
  process.exit(1);
});
