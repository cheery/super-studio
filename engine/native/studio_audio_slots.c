/* studio_audio_slots.c — Super Studio zero-GIL real-time audio slots for Gestate's `host.c`.
 *
 * Implements the exact `host.c` slot ABI (`render_fn`, `mix_fn`, and `int64_t t` at offset 0
 * of state) with zero heap allocations, zero locks, and zero Python callbacks in the render
 * path (`specs/014-gesso-studio-ui-and-gestate-audio.md`).
 *
 * Combines two real-time audio duties in one stereo 48 kHz slot:
 *   1. StemMixerSlot: mixes up to 32 pre-rendered stereo float32 channel buffers (rendered
 *      off-thread through Super Studio's single `engine/mixer_dsp.py` FX truth) with live
 *      smoothed gain/pan/mute/solo controls, sample-accurate gain/pan automation arrays,
 *      and per-channel stereo VU peak readouts.
 *   2. AuditionSynthSlot: 16-voice polyphonic 3-harmonic warm synth supporting BOTH
 *      transport-locked scheduled melody playback (Phrase preview) AND lock-free instant
 *      note auditioning from a SPSC ring while transport is paused (`advancing == 0`).
 */

#include <math.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>

#define STUDIO_MAX_CHANNELS 32
#define STUDIO_MAX_VOICES 16
#define STUDIO_MAX_SAMPLE_VOICES 32
#define STUDIO_AUDITION_RING 64
#define STUDIO_SAMPLE_RING 64
#define STUDIO_TWO_PI 6.28318530717958647692

typedef struct {
    double freq_hz;
    float velocity;
    float dur_sec;
} studio_audition_cmd;

typedef struct {
    const float *pcm;     /* Interleaved stereo float32 (length == frames * 2) */
    int64_t frames;
    float gain;
    int32_t pitch;
    int32_t release_only; /* 0 = trigger one-shot/sustained sample; 1 = release voices matching pitch */
} studio_sample_cmd;

/* Lock-free control block allocated once in Python (`Host.control`) and read in C. */
typedef struct {
    volatile double master_gain;
    volatile double ch_gain[STUDIO_MAX_CHANNELS];
    volatile double ch_pan[STUDIO_MAX_CHANNELS];
    volatile int32_t ch_mute[STUDIO_MAX_CHANNELS];
    volatile int32_t ch_solo[STUDIO_MAX_CHANNELS];
    volatile int32_t any_solo;
    volatile int32_t mix_enabled;
    volatile int32_t notes_enabled;

    /* Single-producer (Python) / single-consumer (C audio thread) audition ring. */
    volatile uint32_t aud_write;
    volatile uint32_t aud_read;
    studio_audition_cmd aud_ring[STUDIO_AUDITION_RING];

    /* Single-producer (C audio thread) / single-consumer (Python drainer) PCM capture ring (`SPEC-038`). */
    volatile int32_t rec_enabled;
    volatile uint32_t rec_cap;
    volatile uint32_t rec_write;
    volatile uint32_t rec_read;
    float *rec_buf;
    void *rec_host;
    volatile int64_t rec_last_host_frame;

    /* Non-destructive live monitoring A/B switches (`SPEC-045` / `WRK-052`, live output only). */
    volatile int32_t mon_mono;
    volatile int32_t mon_laptop;

    /* Lock-free polyphonic PCM sample audition ring (live Revolver WASM voice MIDI preview). */
    volatile uint32_t smp_write;
    volatile uint32_t smp_read;
    studio_sample_cmd smp_ring[STUDIO_SAMPLE_RING];

    /* Lock-free stereo master analyzer ring (`SPEC-095` / `WRK-105`, zero-alloc FFT + LUFS tap). */
    volatile uint32_t ana_cap;
    volatile uint32_t ana_write;
    float *ana_buf;
    volatile int64_t ana_last_host_frame;

    /* Lock-free live Master Bus dynamics (`BUG-124`: comp + limiter parity with offline bounce). */
    volatile int32_t m_comp_enabled;
    volatile int32_t m_lim_enabled;
    volatile double m_comp_thresh_db;
    volatile double m_comp_ratio;
    volatile double m_comp_atk_coeff;
    volatile double m_comp_rel_coeff;
    volatile double m_comp_makeup_lin;
    volatile double m_lim_ceil;
} studio_control_block;

extern int64_t gestate_host_frames(void *h);

typedef struct {
    const float *pcm;       /* Interleaved stereo float32 (length == frames * 2) */
    int64_t frames;
    int64_t offset_frames;  /* Start frame on global timeline (may be negative for lead-in) */
    const float *auto_gain; /* Optional per-frame linear gain automation (length == auto_len) */
    const float *auto_pan;  /* Optional per-frame pan offset [-1, +1] (length == auto_len) */
    int64_t auto_len;
    double smooth_gain;
    double smooth_pan;
    int initialized;
    volatile float peak_l;
    volatile float peak_r;
} studio_channel_buf;

typedef struct {
    int64_t start_frame;
    int64_t end_frame;
    double freq_hz;
    float velocity;
} studio_note_event;

typedef struct {
    int active;
    int scheduled;          /* 1 = driven by transport note_events; 0 = free-running audition */
    int note_index;
    double phase;
    double phase_inc;
    float velocity;
    int64_t age_frames;
    int64_t release_start;  /* >= 0 once released */
    int64_t max_frames;     /* Auto-release deadline for free-running audition */
    float env;
} studio_voice;

typedef struct {
    int active;
    const float *pcm;
    int64_t frames;
    int64_t pos;
    float gain;
    int32_t pitch;
    int32_t releasing;
    float env;
} studio_sample_voice;

typedef struct {
    double b0, b1, b2, a1, a2;
    double z1_l, z2_l;
    double z1_r, z2_r;
} studio_biquad_stereo;

/* IMPORTANT: `int64_t t` MUST remain the first field (offset 0) so `host.c`'s `seek_state`
 * updates it atomically on seek and loop wrap! */
typedef struct {
    int64_t t;
    int32_t sample_rate;
    int32_t num_channels;
    studio_channel_buf channels[STUDIO_MAX_CHANNELS];

    const studio_note_event *notes;
    int32_t num_notes;
    int64_t last_sched_t;

    studio_voice voices[STUDIO_MAX_VOICES];
    studio_sample_voice sample_voices[STUDIO_MAX_SAMPLE_VOICES];
    double smooth_coeff;
    double master_smooth;

    /* Live A/B monitor DSP state (`SPEC-045`): 220 Hz HPF + 2.5 kHz presence shelf + 11 kHz LPF */
    int mon_initialized;
    double mon_mono_smooth;
    double mon_laptop_smooth;
    studio_biquad_stereo mon_hpf;
    studio_biquad_stereo mon_shelf;
    studio_biquad_stereo mon_lpf;

    /* Live audition / MIDI preview stereo VU peaks (drives Mixer `preview` channel meter!) */
    volatile float audition_peak_l;
    volatile float audition_peak_r;

    /* Live Master Bus dynamics state (`BUG-124`, anti-denormal flushed) */
    double m_comp_env;
    double m_comp_gain_sm;
} studio_slot_state;

int32_t studio_control_block_size(void) {
    return (int32_t)sizeof(studio_control_block);
}

void studio_control_init(studio_control_block *ctrl) {
    if (!ctrl) return;
    memset(ctrl, 0, sizeof(*ctrl));
    ctrl->master_gain = 1.0;
    ctrl->mix_enabled = 1;
    ctrl->notes_enabled = 1;
    ctrl->rec_last_host_frame = -1;
    ctrl->m_comp_enabled = 0;
    ctrl->m_lim_enabled = 0;
    ctrl->m_comp_thresh_db = -12.0;
    ctrl->m_comp_ratio = 2.0;
    ctrl->m_comp_atk_coeff = 0.999;
    ctrl->m_comp_rel_coeff = 0.9998;
    ctrl->m_comp_makeup_lin = 1.0;
    ctrl->m_lim_ceil = 0.8912509381337456; /* -1.0 dBFS */
    for (int i = 0; i < STUDIO_MAX_CHANNELS; i++) {
        ctrl->ch_gain[i] = 1.0;
        ctrl->ch_pan[i] = 0.0;
    }
}

void studio_control_push_audition(studio_control_block *ctrl, double freq_hz,
                                  float velocity, float dur_sec) {
    if (!ctrl || !(freq_hz > 10.0)) return;
    if (dur_sec != 0.0f && !(velocity > 0.0f)) return;
    uint32_t w = ctrl->aud_write;
    uint32_t next = (w + 1u) % STUDIO_AUDITION_RING;
    if (next == ctrl->aud_read) return; /* ring full — drop cleanly */
    ctrl->aud_ring[w].freq_hz = freq_hz;
    ctrl->aud_ring[w].velocity = velocity;
    /* dur_sec > 0: one-shot; dur_sec < 0: sustained MIDI Note-On; dur_sec == 0: MIDI Note-Off (`SPEC-049`) */
    if (dur_sec > 0.0f) {
        ctrl->aud_ring[w].dur_sec = dur_sec > 0.02f ? dur_sec : 0.25f;
    } else {
        ctrl->aud_ring[w].dur_sec = dur_sec;
    }
    __sync_synchronize();
    ctrl->aud_write = next;
}

void studio_control_push_sample(studio_control_block *ctrl, const float *pcm,
                                int64_t frames, float gain, int32_t pitch,
                                int32_t release_only) {
    if (!ctrl) return;
    if (!release_only && (!pcm || frames <= 0 || !(gain > 0.0f))) return;
    uint32_t w = ctrl->smp_write;
    uint32_t next = (w + 1u) % STUDIO_SAMPLE_RING;
    if (next == ctrl->smp_read) return; /* ring full — drop cleanly */
    ctrl->smp_ring[w].pcm = pcm;
    ctrl->smp_ring[w].frames = frames;
    ctrl->smp_ring[w].gain = gain;
    ctrl->smp_ring[w].pitch = pitch;
    ctrl->smp_ring[w].release_only = release_only;
    __sync_synchronize();
    ctrl->smp_write = next;
}

static void biquad_set_hpf(studio_biquad_stereo *bq, double sr, double fc, double q) {
    double w0 = STUDIO_TWO_PI * fc / sr;
    double cw = cos(w0), sw = sin(w0);
    double alpha = sw / (2.0 * q);
    double a0 = 1.0 + alpha;
    bq->b0 = (0.5 * (1.0 + cw)) / a0;
    bq->b1 = (-(1.0 + cw)) / a0;
    bq->b2 = bq->b0;
    bq->a1 = (-2.0 * cw) / a0;
    bq->a2 = (1.0 - alpha) / a0;
}

static void biquad_set_lpf(studio_biquad_stereo *bq, double sr, double fc, double q) {
    double w0 = STUDIO_TWO_PI * fc / sr;
    double cw = cos(w0), sw = sin(w0);
    double alpha = sw / (2.0 * q);
    double a0 = 1.0 + alpha;
    bq->b0 = (0.5 * (1.0 - cw)) / a0;
    bq->b1 = (1.0 - cw) / a0;
    bq->b2 = bq->b0;
    bq->a1 = (-2.0 * cw) / a0;
    bq->a2 = (1.0 - alpha) / a0;
}

static void biquad_set_highshelf(studio_biquad_stereo *bq, double sr, double fc, double gain_db) {
    double A = pow(10.0, gain_db / 40.0);
    double w0 = STUDIO_TWO_PI * fc / sr;
    double cw = cos(w0), sw = sin(w0);
    /* S = 1.0 Butterworth shelf slope */
    double alpha = sw * 0.7071067811865475;
    double tsa = 2.0 * sqrt(A) * alpha;
    double a0 = (A + 1.0) - (A - 1.0) * cw + tsa;
    bq->b0 = (A * ((A + 1.0) + (A - 1.0) * cw + tsa)) / a0;
    bq->b1 = (-2.0 * A * ((A - 1.0) + (A + 1.0) * cw)) / a0;
    bq->b2 = (A * ((A + 1.0) + (A - 1.0) * cw - tsa)) / a0;
    bq->a1 = (2.0 * ((A - 1.0) - (A + 1.0) * cw)) / a0;
    bq->a2 = ((A + 1.0) - (A - 1.0) * cw - tsa) / a0;
}

static inline void biquad_step_stereo(studio_biquad_stereo *bq, double *l, double *r) {
    double xl = *l;
    double yl = bq->b0 * xl + bq->z1_l;
    bq->z1_l = bq->b1 * xl - bq->a1 * yl + bq->z2_l;
    bq->z2_l = bq->b2 * xl - bq->a2 * yl;
    if (fabs(bq->z1_l) < 1e-25) bq->z1_l = 0.0;
    if (fabs(bq->z2_l) < 1e-25) bq->z2_l = 0.0;
    *l = yl;

    double xr = *r;
    double yr = bq->b0 * xr + bq->z1_r;
    bq->z1_r = bq->b1 * xr - bq->a1 * yr + bq->z2_r;
    bq->z2_r = bq->b2 * xr - bq->a2 * yr;
    if (fabs(bq->z1_r) < 1e-25) bq->z1_r = 0.0;
    if (fabs(bq->z2_r) < 1e-25) bq->z2_r = 0.0;
    *r = yr;
}

studio_slot_state *studio_slot_new(int32_t sample_rate) {
    studio_slot_state *st = (studio_slot_state *)calloc(1, sizeof(*st));
    if (!st) return NULL;
    int32_t sr = sample_rate > 8000 ? sample_rate : 48000;
    st->sample_rate = sr;
    st->last_sched_t = -1;
    /* ~5 ms one-pole smoother for click-free live fader/pan/monitor toggles */
    st->smooth_coeff = 1.0 - exp(-1.0 / (0.005 * (double)sr));
    st->master_smooth = 1.0;
    st->m_comp_env = 0.0;
    st->m_comp_gain_sm = 1.0;
    double dsr = (double)sr;
    double fc_lpf = dsr * 0.45 < 11000.0 ? dsr * 0.45 : 11000.0;
    biquad_set_hpf(&st->mon_hpf, dsr, 220.0, 0.7071067811865475);
    biquad_set_highshelf(&st->mon_shelf, dsr, 2500.0, 4.5);
    biquad_set_lpf(&st->mon_lpf, dsr, fc_lpf, 0.7071067811865475);
    return st;
}

void studio_slot_free(studio_slot_state *st) {
    free(st);
}

int32_t studio_slot_set_channel(studio_slot_state *st, int32_t ch_idx,
                                const float *pcm, int64_t frames,
                                int64_t offset_frames,
                                const float *auto_gain, const float *auto_pan,
                                int64_t auto_len) {
    if (!st || ch_idx < 0 || ch_idx >= STUDIO_MAX_CHANNELS) return -1;
    studio_channel_buf *ch = &st->channels[ch_idx];
    ch->pcm = pcm;
    ch->frames = frames > 0 ? frames : 0;
    ch->offset_frames = offset_frames;
    ch->auto_gain = auto_gain;
    ch->auto_pan = auto_pan;
    ch->auto_len = auto_len > 0 ? auto_len : 0;
    ch->initialized = 0;
    ch->peak_l = 0.0f;
    ch->peak_r = 0.0f;
    if (ch_idx + 1 > st->num_channels) {
        st->num_channels = ch_idx + 1;
    }
    return 0;
}

void studio_slot_set_notes(studio_slot_state *st,
                           const studio_note_event *notes, int32_t num_notes) {
    if (!st) return;
    st->notes = notes;
    st->num_notes = num_notes > 0 ? num_notes : 0;
    st->last_sched_t = -1;
}

void studio_slot_take_channel_peak(studio_slot_state *st, int32_t ch_idx,
                                   float *out_l, float *out_r) {
    if (!st || ch_idx < 0 || ch_idx >= STUDIO_MAX_CHANNELS) {
        if (out_l) *out_l = 0.0f;
        if (out_r) *out_r = 0.0f;
        return;
    }
    studio_channel_buf *ch = &st->channels[ch_idx];
    float l = ch->peak_l;
    float r = ch->peak_r;
    ch->peak_l = 0.0f;
    ch->peak_r = 0.0f;
    if (out_l) *out_l = l;
    if (out_r) *out_r = r;
}

void studio_slot_take_audition_peak(studio_slot_state *st,
                                    float *out_l, float *out_r) {
    if (!st) {
        if (out_l) *out_l = 0.0f;
        if (out_r) *out_r = 0.0f;
        return;
    }
    float l = st->audition_peak_l;
    float r = st->audition_peak_r;
    st->audition_peak_l = 0.0f;
    st->audition_peak_r = 0.0f;
    if (out_l) *out_l = l;
    if (out_r) *out_r = r;
}

static void spawn_voice(studio_slot_state *st, double freq_hz, float vel,
                        int scheduled, int note_index, int64_t max_frames) {
    int pick = -1;
    int64_t oldest_age = -1;
    for (int i = 0; i < STUDIO_MAX_VOICES; i++) {
        if (!st->voices[i].active) {
            pick = i;
            break;
        }
        if (st->voices[i].age_frames > oldest_age) {
            oldest_age = st->voices[i].age_frames;
            pick = i;
        }
    }
    if (pick < 0) return;
    studio_voice *v = &st->voices[pick];
    v->active = 1;
    v->scheduled = scheduled;
    v->note_index = note_index;
    v->phase = 0.0;
    v->phase_inc = STUDIO_TWO_PI * freq_hz / (double)st->sample_rate;
    v->velocity = vel;
    v->age_frames = 0;
    v->release_start = -1;
    v->max_frames = max_frames;
    v->env = 0.0f;
}

static inline float soft_limit(float x) {
    if (!isfinite(x)) return 0.0f;
    /* C1-smooth soft-knee saturator: linear identity on [-0.85, +0.85], continuous
     * slope = 1.0 at ±0.85, smoothly asymptoting to ±0.98 (-0.18 dBFS) with ZERO
     * step discontinuity (`BUG-055`, replacing the old 0.98 -> tanhf(0.98)=0.753 cliff). */
    const float knee = 0.85f;
    const float span = 0.13f;
    if (x > knee) {
        return knee + span * tanhf((x - knee) / span);
    }
    if (x < -knee) {
        return -knee + span * tanhf((x + knee) / span);
    }
    return x;
}

static void render_core(studio_slot_state *st, float *out, int64_t n,
                        studio_control_block *ctrl, int accumulate,
                        double g0, double g1) {
    if (!st || !out || n <= 0) return;

    /* 1. Drain any free-running instant audition & live MIDI Note-On/Off commands (`SPEC-049`) */
    if (ctrl) {
        double inc_tol = STUDIO_TWO_PI * 0.5 / (double)st->sample_rate;
        while (ctrl->aud_read != ctrl->aud_write) {
            uint32_t r = ctrl->aud_read;
            studio_audition_cmd cmd = ctrl->aud_ring[r];
            __sync_synchronize();
            ctrl->aud_read = (r + 1u) % STUDIO_AUDITION_RING;
            double target_inc = STUDIO_TWO_PI * cmd.freq_hz / (double)st->sample_rate;
            if (cmd.dur_sec == 0.0f) {
                /* Release matching sustained free-running voice(s) cleanly */
                for (int vi = 0; vi < STUDIO_MAX_VOICES; vi++) {
                    studio_voice *v = &st->voices[vi];
                    if (v->active && !v->scheduled && v->release_start < 0 &&
                        fabs(v->phase_inc - target_inc) <= inc_tol) {
                        v->release_start = v->age_frames;
                    }
                }
            } else if (cmd.dur_sec < 0.0f) {
                /* Sustained MIDI Note-On: release duplicate pitch then spawn up to 15 s safety hold */
                for (int vi = 0; vi < STUDIO_MAX_VOICES; vi++) {
                    studio_voice *v = &st->voices[vi];
                    if (v->active && !v->scheduled && v->release_start < 0 &&
                        fabs(v->phase_inc - target_inc) <= inc_tol) {
                        v->release_start = v->age_frames;
                    }
                }
                int64_t max_f = (int64_t)st->sample_rate * 15;
                spawn_voice(st, cmd.freq_hz, cmd.velocity, 0, -1, max_f);
            } else {
                int64_t max_f = (int64_t)(cmd.dur_sec * (float)st->sample_rate);
                if (max_f < 256) max_f = 256;
                spawn_voice(st, cmd.freq_hz, cmd.velocity, 0, -1, max_f);
            }
        }
        /* 1b. Drain lock-free polyphonic PCM sample triggers/releases (live Revolver WASM MIDI preview) */
        while (ctrl->smp_read != ctrl->smp_write) {
            uint32_t sr_i = ctrl->smp_read;
            studio_sample_cmd scmd = ctrl->smp_ring[sr_i];
            __sync_synchronize();
            ctrl->smp_read = (sr_i + 1u) % STUDIO_SAMPLE_RING;
            if (scmd.release_only) {
                for (int si = 0; si < STUDIO_MAX_SAMPLE_VOICES; si++) {
                    studio_sample_voice *sv = &st->sample_voices[si];
                    if (sv->active && (scmd.pitch < 0 || sv->pitch == scmd.pitch) && !sv->releasing) {
                        sv->releasing = 1;
                    }
                }
            } else if (scmd.pcm && scmd.frames > 0) {
                int pick = -1;
                int64_t oldest_pos = -1;
                for (int si = 0; si < STUDIO_MAX_SAMPLE_VOICES; si++) {
                    if (!st->sample_voices[si].active) {
                        pick = si;
                        break;
                    }
                    if (st->sample_voices[si].pos > oldest_pos) {
                        oldest_pos = st->sample_voices[si].pos;
                        pick = si;
                    }
                }
                if (pick >= 0) {
                    studio_sample_voice *sv = &st->sample_voices[pick];
                    sv->active = 1;
                    sv->pcm = scmd.pcm;
                    sv->frames = scmd.frames;
                    sv->pos = 0;
                    sv->gain = scmd.gain;
                    sv->pitch = scmd.pitch;
                    sv->releasing = 0;
                    sv->env = 1.0f;
                }
            }
        }
    }

    int64_t t0 = st->t;
    /* Detect seek or loop jump so scheduled voices reset cleanly */
    if (st->last_sched_t >= 0 && t0 != st->last_sched_t) {
        for (int i = 0; i < STUDIO_MAX_VOICES; i++) {
            if (st->voices[i].active && st->voices[i].scheduled) {
                st->voices[i].active = 0;
            }
        }
    }

    int mix_on = ctrl ? ctrl->mix_enabled : 1;
    int notes_on = ctrl ? ctrl->notes_enabled : 1;
    /* Pick up notes already ringing across t0 on a mid-phrase live hot-swap (BUG-035) */
    if (st->last_sched_t < 0 && notes_on && st->notes && st->num_notes > 0) {
        for (int32_t k = 0; k < st->num_notes; k++) {
            if (st->notes[k].start_frame < t0 && st->notes[k].end_frame > t0) {
                spawn_voice(st, st->notes[k].freq_hz, st->notes[k].velocity,
                            1, k, st->notes[k].end_frame - t0);
            }
        }
    }
    int any_solo = ctrl ? ctrl->any_solo : 0;
    double target_master = ctrl ? ctrl->master_gain : 1.0;
    if (target_master < 0.0) target_master = 0.0;
    if (target_master > 4.0) target_master = 4.0;
    double target_mono = (ctrl && ctrl->mon_mono) ? 1.0 : 0.0;
    double target_laptop = (ctrl && ctrl->mon_laptop) ? 1.0 : 0.0;
    if (!st->mon_initialized) {
        st->mon_mono_smooth = target_mono;
        st->mon_laptop_smooth = target_laptop;
        st->mon_initialized = 1;
    }

    double k_sm = st->smooth_coeff;
    double inv_n = n > 1 ? 1.0 / (double)n : 1.0;
    int m_comp_on = (ctrl && ctrl->m_comp_enabled && ctrl->m_comp_ratio > 1.01) ? 1 : 0;
    double mc_thresh = ctrl ? ctrl->m_comp_thresh_db : -12.0;
    double mc_slope = m_comp_on ? (1.0 - 1.0 / ctrl->m_comp_ratio) : 0.0;
    double mc_atk = ctrl ? ctrl->m_comp_atk_coeff : 0.999;
    double mc_rel = ctrl ? ctrl->m_comp_rel_coeff : 0.9998;
    double mc_mk = (ctrl && ctrl->m_comp_makeup_lin > 0.01 && ctrl->m_comp_makeup_lin < 8.0) ? ctrl->m_comp_makeup_lin : 1.0;
    int m_lim_on = (ctrl && ctrl->m_lim_enabled && ctrl->m_lim_ceil > 0.01) ? 1 : 0;
    double ml_ceil = m_lim_on ? ctrl->m_lim_ceil : 1.0;
    double ml_inv_ceil = m_lim_on ? (1.0 / ml_ceil) : 1.0;

    /* Attack = 8 ms, release = 80 ms for click-free audition synth */
    float att_step = 1.0f / (float)(0.008 * (double)st->sample_rate + 1.0);
    float rel_step = 1.0f / (float)(0.080 * (double)st->sample_rate + 1.0);

    for (int64_t i = 0; i < n; i++) {
        int64_t cur_t = t0 + i;
        double sum_l = 0.0;
        double sum_r = 0.0;

        /* 2. Mix pre-rendered stereo stem channels with live smoothed fader/pan + automation */
        if (mix_on && st->num_channels > 0) {
            for (int c = 0; c < st->num_channels; c++) {
                studio_channel_buf *ch = &st->channels[c];
                if (!ch->pcm || ch->frames <= 0) continue;

                double t_gain = ctrl ? ctrl->ch_gain[c] : 1.0;
                double t_pan = ctrl ? ctrl->ch_pan[c] : 0.0;
                int muted = ctrl ? ctrl->ch_mute[c] : 0;
                int solo = ctrl ? ctrl->ch_solo[c] : 0;
                if (muted || (any_solo && !solo)) {
                    t_gain = 0.0;
                }
                if (t_gain < 0.0) t_gain = 0.0;
                if (t_gain > 4.0) t_gain = 4.0;
                if (t_pan < -1.0) t_pan = -1.0;
                if (t_pan > 1.0) t_pan = 1.0;

                if (!ch->initialized) {
                    ch->smooth_gain = t_gain;
                    ch->smooth_pan = t_pan;
                    ch->initialized = 1;
                } else {
                    ch->smooth_gain += k_sm * (t_gain - ch->smooth_gain);
                    ch->smooth_pan += k_sm * (t_pan - ch->smooth_pan);
                }

                int64_t local = cur_t - ch->offset_frames;
                if (local < 0 || local >= ch->frames) continue;

                double ag = 1.0;
                double ap = 0.0;
                if (ch->auto_gain && cur_t >= 0 && cur_t < ch->auto_len) {
                    ag = (double)ch->auto_gain[cur_t];
                }
                if (ch->auto_pan && cur_t >= 0 && cur_t < ch->auto_len) {
                    ap = (double)ch->auto_pan[cur_t];
                }

                double g = ch->smooth_gain * ag;
                double p = ch->smooth_pan + ap;
                if (p < -1.0) p = -1.0;
                if (p > 1.0) p = 1.0;

                /* Constant-power stereo pan law */
                double angle = (p + 1.0) * 0.7853981633974483; /* pi/4 */
                double gl = cos(angle) * 1.4142135623730951 * g;
                double gr = sin(angle) * 1.4142135623730951 * g;

                double sl = (double)ch->pcm[local * 2] * gl;
                double sr = (double)ch->pcm[local * 2 + 1] * gr;
                sum_l += sl;
                sum_r += sr;

                float al = (float)fabs(sl);
                float ar = (float)fabs(sr);
                if (al > ch->peak_l) ch->peak_l = al;
                if (ar > ch->peak_r) ch->peak_r = ar;
            }
        }

        /* 3. Trigger scheduled phrase notes at their exact frame */
        if (notes_on && st->notes && st->num_notes > 0) {
            for (int32_t k = 0; k < st->num_notes; k++) {
                if (st->notes[k].start_frame == cur_t) {
                    spawn_voice(st, st->notes[k].freq_hz, st->notes[k].velocity,
                                1, k, st->notes[k].end_frame - st->notes[k].start_frame);
                }
            }
        }

        /* 4. Render active polyphonic audition/melody voices */
        double synth_sum = 0.0;
        for (int vi = 0; vi < STUDIO_MAX_VOICES; vi++) {
            studio_voice *v = &st->voices[vi];
            if (!v->active) continue;

            int should_release = 0;
            if (v->scheduled && st->notes && v->note_index >= 0 && v->note_index < st->num_notes) {
                if (cur_t >= st->notes[v->note_index].end_frame) should_release = 1;
            } else if (v->age_frames >= v->max_frames) {
                should_release = 1;
            }

            if (should_release && v->release_start < 0) {
                v->release_start = v->age_frames;
            }

            if (v->release_start >= 0) {
                v->env -= rel_step;
                if (v->env <= 0.0f) {
                    v->env = 0.0f;
                    v->active = 0;
                    continue;
                }
            } else {
                v->env += att_step;
                if (v->env > 1.0f) v->env = 1.0f;
            }

            double ph = v->phase;
            double osc = sin(ph) + 0.35 * sin(2.0 * ph) + 0.14 * sin(3.0 * ph);
            /* Gentle acoustic decay during sustain */
            double decay = exp(-1.6 * (double)v->age_frames / (double)st->sample_rate);
            synth_sum += osc * 0.22 * (double)v->velocity * (double)v->env * (0.35 + 0.65 * decay);

            v->phase += v->phase_inc;
            if (v->phase > STUDIO_TWO_PI) v->phase -= STUDIO_TWO_PI;
            v->age_frames++;
        }
        double aud_l = synth_sum;
        double aud_r = synth_sum;

        /* 4b. Mix active polyphonic live sample audition voices (WASM Revolver Voice MIDI preview) */
        for (int si = 0; si < STUDIO_MAX_SAMPLE_VOICES; si++) {
            studio_sample_voice *sv = &st->sample_voices[si];
            if (!sv->active || !sv->pcm || sv->pos >= sv->frames) {
                sv->active = 0;
                continue;
            }
            if (sv->releasing) {
                sv->env -= rel_step;
                if (sv->env <= 0.0f) {
                    sv->env = 0.0f;
                    sv->active = 0;
                    continue;
                }
            }
            double g_sv = (double)sv->gain * (double)sv->env;
            aud_l += (double)sv->pcm[sv->pos * 2] * g_sv;
            aud_r += (double)sv->pcm[sv->pos * 2 + 1] * g_sv;
            sv->pos++;
            if (sv->pos >= sv->frames) {
                sv->active = 0;
            }
        }
        sum_l += aud_l;
        sum_r += aud_r;
        float a_pl = (float)fabs(aud_l);
        float a_pr = (float)fabs(aud_r);
        if (a_pl > st->audition_peak_l) st->audition_peak_l = a_pl;
        if (a_pr > st->audition_peak_r) st->audition_peak_r = a_pr;

        /* 4c. Live Master Bus dynamics (`BUG-124`: comp -> limiter before Master Fader, matching offline bounce!) */
        if (m_comp_on) {
            double det_sq = 0.5 * (sum_l * sum_l + sum_r * sum_r);
            double det = sqrt(det_sq > 1e-14 ? det_sq : 0.0);
            double env = st->m_comp_env;
            env = (det > env) ? (mc_atk * env + (1.0 - mc_atk) * det)
                              : (mc_rel * env + (1.0 - mc_rel) * det);
            if (env < 1e-24) env = 0.0;
            st->m_comp_env = env;
            double target_g = mc_mk;
            if (env > 1e-7) {
                double env_db = 20.0 * log10(env);
                if (env_db > mc_thresh) {
                    double gr_db = (env_db - mc_thresh) * mc_slope;
                    target_g = pow(10.0, -gr_db / 20.0) * mc_mk;
                }
            }
            st->m_comp_gain_sm += k_sm * (target_g - st->m_comp_gain_sm);
            sum_l *= st->m_comp_gain_sm;
            sum_r *= st->m_comp_gain_sm;
        } else {
            st->m_comp_gain_sm += k_sm * (1.0 - st->m_comp_gain_sm);
            if (fabs(st->m_comp_gain_sm - 1.0) > 1e-6) {
                sum_l *= st->m_comp_gain_sm;
                sum_r *= st->m_comp_gain_sm;
            }
        }
        if (m_lim_on) {
            sum_l = ml_ceil * tanh(sum_l * ml_inv_ceil);
            sum_r = ml_ceil * tanh(sum_r * ml_inv_ceil);
        }

        /* 5. Smooth master gain + optional host crossfade ramp */
        st->master_smooth += k_sm * (target_master - st->master_smooth);
        double ramp = 1.0;
        if (accumulate) {
            double u = (double)i * inv_n;
            ramp = g0 + (g1 - g0) * u;
            if (ramp < 0.0) ramp = 0.0;
            if (ramp > 1.0) ramp = 1.0;
        }
        double ml = sum_l * st->master_smooth * ramp;
        double mr = sum_r * st->master_smooth * ramp;

        /* 6. Non-destructive live monitoring A/B (`Mono` + `Laptop Sim`, `SPEC-045`) */
        st->mon_mono_smooth += k_sm * (target_mono - st->mon_mono_smooth);
        if (st->mon_mono_smooth > 1e-6) {
            double mid = 0.5 * (ml + mr);
            double wm = st->mon_mono_smooth;
            ml = ml * (1.0 - wm) + mid * wm;
            mr = mr * (1.0 - wm) + mid * wm;
        }
        st->mon_laptop_smooth += k_sm * (target_laptop - st->mon_laptop_smooth);
        if (st->mon_laptop_smooth > 1e-6 || target_laptop > 0.5) {
            double fl = ml, fr = mr;
            biquad_step_stereo(&st->mon_hpf, &fl, &fr);
            biquad_step_stereo(&st->mon_shelf, &fl, &fr);
            biquad_step_stereo(&st->mon_lpf, &fl, &fr);
            double wl = st->mon_laptop_smooth;
            ml = ml * (1.0 - wl) + fl * wl;
            mr = mr * (1.0 - wl) + fr * wl;
        }

        float raw_l = (float)ml;
        float raw_r = (float)mr;

        if (accumulate) {
            out[i * 2] = soft_limit(out[i * 2] + raw_l);
            out[i * 2 + 1] = soft_limit(out[i * 2 + 1] + raw_r);
        } else {
            out[i * 2] = soft_limit(raw_l);
            out[i * 2 + 1] = soft_limit(raw_r);
        }
    }

    st->t = t0 + n;
    st->last_sched_t = st->t;
}

/* Host.c ABI entry point 1: fill stereo interleaved float32 output buffer. */
static inline void studio_rec_capture(studio_control_block *ctrl, const float *out,
                                      int64_t n, int is_mix) {
    if (!ctrl || !ctrl->rec_enabled || !ctrl->rec_buf || ctrl->rec_cap == 0 || n <= 0) {
        return;
    }
    uint32_t cap = ctrl->rec_cap;
    int64_t hf = ctrl->rec_host ? gestate_host_frames(ctrl->rec_host) : -2;
    /* Within a single host block (`h->frames` unchanged), the 2nd (`leaving`) mix call
     * overwrites the 1st (`current`) mix call with the finalized crossfaded sum (`BUG-048`).
     * Every new host block (render, single-call fade mix, or 1st crossfade mix) advances `rec_write`. */
    int same_block = (is_mix && hf >= 0 && hf == ctrl->rec_last_host_frame);
    uint32_t w = ctrl->rec_write;
    uint32_t base_w = same_block ? (w - (uint32_t)n) : w;
    for (int64_t i = 0; i < n; i++) {
        uint32_t idx = (base_w + (uint32_t)i) % cap;
        ctrl->rec_buf[idx * 2] = out[i * 2];
        ctrl->rec_buf[idx * 2 + 1] = out[i * 2 + 1];
    }
    __sync_synchronize();
    if (!same_block) {
        ctrl->rec_last_host_frame = hf;
        ctrl->rec_write = w + (uint32_t)n;
    }
}

static inline void studio_ana_capture(studio_control_block *ctrl, const float *out,
                                      int64_t n, int is_mix) {
    if (!ctrl || !ctrl->ana_buf || ctrl->ana_cap == 0 || n <= 0) {
        return;
    }
    uint32_t cap = ctrl->ana_cap;
    int64_t hf = ctrl->rec_host ? gestate_host_frames(ctrl->rec_host) : -2;
    int same_block = (is_mix && hf >= 0 && hf == ctrl->ana_last_host_frame);
    uint32_t w = ctrl->ana_write;
    uint32_t base_w = same_block ? (w - (uint32_t)n) : w;
    for (int64_t i = 0; i < n; i++) {
        uint32_t idx = (base_w + (uint32_t)i) % cap;
        ctrl->ana_buf[idx * 2] = out[i * 2];
        ctrl->ana_buf[idx * 2 + 1] = out[i * 2 + 1];
    }
    __sync_synchronize();
    if (!same_block) {
        ctrl->ana_last_host_frame = hf;
        ctrl->ana_write = w + (uint32_t)n;
    }
}

void studio_render_block_f32(void *state, float *out, int64_t n, void *control) {
    studio_control_block *ctrl = (studio_control_block *)control;
    render_core((studio_slot_state *)state, out, n, ctrl, 0, 1.0, 1.0);
    studio_rec_capture(ctrl, out, n, 0);
    studio_ana_capture(ctrl, out, n, 0);
}

/* Host.c ABI entry point 2: accumulate ramped stereo interleaved float32 for click-free crossfade. */
void studio_render_block_mix_f32(void *state, float *out, int64_t n, void *control,
                                 double g0, double g1) {
    studio_control_block *ctrl = (studio_control_block *)control;
    render_core((studio_slot_state *)state, out, n, ctrl, 1, g0, g1);
    studio_rec_capture(ctrl, out, n, 1);
    studio_ana_capture(ctrl, out, n, 1);
}

/* Fast GIL-free native DSP kernels for `engine/mixer_dsp.py` (`BUG-038`).
 * Direct Form II Transposed causal IIR cascade in float64 precision (exact parity with `lfilter`). */
void studio_biquad_cascade_f64(double *stereo, int64_t frames,
                               const double *sections_5xn, int32_t n_sections) {
    if (!stereo || !sections_5xn || frames <= 0 || n_sections <= 0) return;
    for (int32_t s = 0; s < n_sections; s++) {
        const double b0 = sections_5xn[s * 5 + 0];
        const double b1 = sections_5xn[s * 5 + 1];
        const double b2 = sections_5xn[s * 5 + 2];
        const double a1 = sections_5xn[s * 5 + 3];
        const double a2 = sections_5xn[s * 5 + 4];
        double z1_l = 0.0, z2_l = 0.0;
        double z1_r = 0.0, z2_r = 0.0;
        for (int64_t i = 0; i < frames; i++) {
            double xl = stereo[i * 2];
            if (xl != 0.0 || z1_l != 0.0 || z2_l != 0.0) {
                double yl = b0 * xl + z1_l;
                z1_l = b1 * xl - a1 * yl + z2_l;
                z2_l = b2 * xl - a2 * yl;
                /* Flush IEEE-754 subnormals to prevent 100x x86 FPU traps on silent track gaps */
                if (fabs(z1_l) < 1e-25) z1_l = 0.0;
                if (fabs(z2_l) < 1e-25) z2_l = 0.0;
                stereo[i * 2] = yl;
            }

            double xr = stereo[i * 2 + 1];
            if (xr != 0.0 || z1_r != 0.0 || z2_r != 0.0) {
                double yr = b0 * xr + z1_r;
                z1_r = b1 * xr - a1 * yr + z2_r;
                z2_r = b2 * xr - a2 * yr;
                if (fabs(z1_r) < 1e-25) z1_r = 0.0;
                if (fabs(z2_r) < 1e-25) z2_r = 0.0;
                stereo[i * 2 + 1] = yr;
            }
        }
    }
}

/* Fast GIL-free 1-pole attack/release envelope follower for `engine/mixer_dsp.py::_apply_compressor`. */
void studio_compressor_env_f64(const double *block_rms, double *env_out,
                               int64_t n_blocks, double atk_coeff, double rel_coeff) {
    if (!block_rms || !env_out || n_blocks <= 0) return;
    double cur = 0.0;
    const double one_m_atk = 1.0 - atk_coeff;
    const double one_m_rel = 1.0 - rel_coeff;
    for (int64_t i = 0; i < n_blocks; i++) {
        double v = block_rms[i];
        cur = (v > cur) ? (atk_coeff * cur + one_m_atk * v) : (rel_coeff * cur + one_m_rel * v);
        env_out[i] = cur;
    }
}

/* Stateful stereo biquad cascade for 30 Hz ITU-R BS.1770 K-weighted live LUFS (`SPEC-095`). */
void studio_biquad_stateful_f64(double *stereo, int64_t frames,
                                const double *sections_5xn, double *state_4xn,
                                int32_t n_sections) {
    if (!stereo || !sections_5xn || !state_4xn || frames <= 0 || n_sections <= 0) return;
    for (int32_t s = 0; s < n_sections; s++) {
        const double b0 = sections_5xn[s * 5 + 0];
        const double b1 = sections_5xn[s * 5 + 1];
        const double b2 = sections_5xn[s * 5 + 2];
        const double a1 = sections_5xn[s * 5 + 3];
        const double a2 = sections_5xn[s * 5 + 4];
        double z1_l = state_4xn[s * 4 + 0];
        double z2_l = state_4xn[s * 4 + 1];
        double z1_r = state_4xn[s * 4 + 2];
        double z2_r = state_4xn[s * 4 + 3];
        for (int64_t i = 0; i < frames; i++) {
            double xl = stereo[i * 2];
            double yl = b0 * xl + z1_l;
            z1_l = b1 * xl - a1 * yl + z2_l;
            z2_l = b2 * xl - a2 * yl;
            stereo[i * 2] = yl;

            double xr = stereo[i * 2 + 1];
            double yr = b0 * xr + z1_r;
            z1_r = b1 * xr - a1 * yr + z2_r;
            z2_r = b2 * xr - a2 * yr;
            stereo[i * 2 + 1] = yr;
        }
        state_4xn[s * 4 + 0] = fabs(z1_l) < 1e-25 ? 0.0 : z1_l;
        state_4xn[s * 4 + 1] = fabs(z2_l) < 1e-25 ? 0.0 : z2_l;
        state_4xn[s * 4 + 2] = fabs(z1_r) < 1e-25 ? 0.0 : z1_r;
        state_4xn[s * 4 + 3] = fabs(z2_r) < 1e-25 ? 0.0 : z2_r;
    }
}
