# SPEC-077: Shared FX Chain Binding & Forking in Mixer FX Rack (`WRK-079`)

## Problem

In Super Studio's Provenance DAG, `fx_chain` is already an independent first-class node referenced by `mix_channel.payload["fx_chain_node_id"]` and `mix_board.payload["fx_chain_node_id"]`, and both offline bounce (`engine/runner_mix.py`) and live playback (`ui/gesso/audio.py`) already process shared `fx_chain` nodes 1:1. However, Mixer channels had no UI dropdown or CommandBus verb to bind multiple channels to one shared `fx_chain` (e.g. one shared sidechain ducking compressor across 6 backing channels) or fork a shared chain into a private copy.

## Invariants

1. **Zero Schema Change:** Uses existing `fx_chain_node_id` on `mix_channel` / `mix_board` (`0` v1 hash drift).
2. **1-Step Undo & Fail-Closed Validation:** Both `mixer.set_fx_chain` and `mixer.fork_fx_chain` validate target kinds (`mix_channel` / `mix_board` and `fx_chain`) and editable status fail-closed with atomic Undo/Redo.
3. **Clear Shared Indicator:** When `>= 2` `mix_channel` / `mix_board` nodes reference the same `fx_chain`, the FX Rack header displays an amber `×N` shared pill and a `Fork` button so users never edit a shared chain by surprise.

## Shared Seam Contracts

- `mixer.set_fx_chain <channel_or_board_id> <fx_chain_id>`: binds `fx_chain_node_id` on the target `mix_channel` or `mix_board` to `<fx_chain_id>`, triggering live audio resync (`on_graph_changed`).
- `mixer.fork_fx_chain <channel_or_board_id> [name=...]`: deep-copies the target's current `fx_chain` (or creates an empty one if none) as a new editable `fx_chain` node and binds `fx_chain_node_id` to the new private copy.
- Mixer FX Rack header (`ui/gesso/handlers_mix.py::_render_fx_chain_header_bar`): renders compact `FX · <owner>` title, `fx_chain_sel` dropdown (showing all `fx_chain` nodes with `(N ch)` suffix when shared), amber `×N` shared badge when `N >= 2`, and `btn_fx_fork` (`Fork` / `+ New`).

## Worked Examples

### POS-01: Share One FX Chain Across Two Channels & Edit Once
- `mixer.set_fx_chain ch_b <ch_a_fx_id>` binds `ch_b` to `ch_a`'s `fx_chain` (`use_count == 2`).
- Adding a high-pass filter (`fx.add_module <fx_id> type=hpf freq_hz=800`) immediately filters BOTH `ch_a` and `ch_b` in offline bounce (`render_track_against_mixer`) and live audio.
- `mixer.fork_fx_chain ch_b` gives `ch_b` its own cloned `fx_chain` (`use_count == 1` on both); subsequent edits on `ch_b`'s chain do not affect `ch_a`.

### NEG-01: Fail-Closed Invalid Targets
- `mixer.set_fx_chain phrase_piano fx_0001` -> error (`Expected mix_channel or mix_board`).
- `mixer.set_fx_chain ch_piano phrase_piano` -> error (`Expected fx_chain`).
- `mixer.fork_fx_chain phrase_piano` -> error (`Expected mix_channel or mix_board`).
