// Super Studio Browser AudioWorklet for Portable Gestate WASM Cartridges (`WRK-014` / `SPEC-013`).
// Bit-identical ABI to `engine/wasm_worker.mjs` and `gestate/online-worklet.js`.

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

class SuperStudioWasmProcessor extends AudioWorkletProcessor {
  constructor(options) {
    super();
    const o = options.processorOptions || {};
    this.channels = o.channels === 2 ? 2 : 1;
    this.slotCount = Math.max(1, Number(o.slotCount || 1) | 0);
    this.slotTypes = Array.isArray(o.slotTypes) ? o.slotTypes : new Array(this.slotCount).fill("Float");
    this.banks = o.banks || {};
    this.overrides = new Map();
    for (const [s, v] of Object.entries(o.initSlots || {})) {
      this.overrides.set(Number(s), Number(v));
    }

    this.held = {};
    for (const [name, rows] of Object.entries(this.banks)) {
      this.held[name] = rows.map(() => ({ key: null, released: null }));
    }

    const inst = new WebAssembly.Instance(o.module, { env: HOST_MATH });
    this.ex = inst.exports;
    const heap =
      this.ex.__heap_base !== undefined
        ? typeof this.ex.__heap_base === "number"
          ? this.ex.__heap_base
          : Number(this.ex.__heap_base.value)
        : 65536;
    const stateBytes = Math.max(0, Number(o.stateBytes || 4096) | 0);
    const quantum = Math.max(128, Number(o.quantum || 128) | 0);
    this.statePtr = (heap + 7) & ~7;
    this.outPtr = (this.statePtr + stateBytes + 7) & ~7;
    this.slotsPtr = (this.outPtr + 8 * quantum * this.channels + 7) & ~7;
    const need = this.slotsPtr + 8 * this.slotCount + 32;
    while (this.ex.memory.buffer.byteLength < need) this.ex.memory.grow(1);
    new Uint8Array(this.ex.memory.buffer, this.statePtr, stateBytes).fill(0);
    new Uint8Array(this.ex.memory.buffer, this.slotsPtr, 8 * this.slotCount).fill(0);

    this.t = 0;
    this.port.onmessage = (e) => {
      const d = e.data || {};
      if ("slot" in d) this.overrides.set(Number(d.slot), Number(d.value));
      for (const [s, v] of d.set || []) this.overrides.set(Number(s), Number(v));
      if (d.note) this._handleNote(d.note);
    };
  }

  _writeSlot(f64, i64, base, slot, val) {
    if (this.slotTypes[slot] === "Int") i64[base + slot] = BigInt(Math.round(val));
    else f64[base + slot] = Number(val);
  }

  _handleNote(n) {
    const bankName = n.bank || Object.keys(this.banks)[0];
    const rows = this.banks[bankName];
    const voices = this.held[bankName];
    if (!rows || !voices) return;
    if (n.on) {
      let pick = -1;
      let best = null;
      for (let i = 0; i < voices.length; i++) {
        if (voices[i].key !== null && voices[i].released === null) continue;
        const r = voices[i].released === null ? -1 : voices[i].released;
        if (best === null || r < best) {
          best = r;
          pick = i;
        }
      }
      if (pick < 0) pick = 0;
      voices[pick] = { key: n.key, released: null };
      const slots = rows[pick];
      this.overrides.set(slots[0], this.t + 1);
      this.overrides.set(slots[1], 0);
      const carry = [Number(n.key || 60), Number(n.velocity || 100)];
      for (let f = 0; f < slots.length - 2; f++) {
        this.overrides.set(slots[2 + f], f < carry.length ? carry[f] : 0);
      }
    } else {
      for (let i = 0; i < voices.length; i++) {
        if (voices[i].key === n.key && voices[i].released === null) {
          voices[i].released = this.t;
          this.overrides.set(rows[i][1], this.t + 1);
        }
      }
    }
  }

  process(_inputs, outputs) {
    const out = outputs[0];
    if (!out || !out.length) return true;
    const n = out[0].length;
    const mem = this.ex.memory.buffer;
    const f64 = new Float64Array(mem);
    const i64 = new BigInt64Array(mem);
    const base = this.slotsPtr >> 3;
    for (const [slot, val] of this.overrides) {
      if (slot >= 0 && slot < this.slotCount) this._writeSlot(f64, i64, base, slot, val);
    }
    this.ex.render_block(this.statePtr, this.outPtr, BigInt(n), this.slotsPtr);
    const got = new Float64Array(this.ex.memory.buffer, this.outPtr, n * this.channels);
    for (let c = 0; c < out.length; c++) {
      const dst = out[c];
      const srcCh = c < this.channels ? c : 0;
      for (let i = 0; i < n; i++) {
        const v = got[i * this.channels + srcCh];
        dst[i] = Number.isFinite(v) ? Math.max(-4.0, Math.min(4.0, v)) : 0.0;
      }
    }
    this.t += n;
    return true;
  }
}

registerProcessor("super-studio-wasm", SuperStudioWasmProcessor);
