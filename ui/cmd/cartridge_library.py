"""CommandBus verbs for Scalable Cartridge Browser, Favorites & Audio-Fingerprint Discovery (`SPEC-053` / `WRK-061`)."""
from __future__ import annotations

from engine.cartridge_library import (
    CartridgeLibraryStore,
    find_similar_entries,
    index_cartridge_fingerprint,
    scan_cartridge_index,
    search_cartridge_entries,
)
from .shared import *  # noqa: F401,F403


class CmdCartridgeLibraryMixin:
    def _cartridge_library_store(self) -> CartridgeLibraryStore:
        st = getattr(self.controller, "_cartridge_library_store", None)
        if st is None:
            st = CartridgeLibraryStore()
            self.controller._cartridge_library_store = st
        return st

    def _dispatch_cartridge_library(
        self,
        cmd: ParsedCommand,
        v: str,
        args: tuple[str, ...],
        kw: dict[str, str],
        c: StudioApp,
        g: Any,
    ) -> tuple[str, dict[str, Any], bool, str] | None:
        if v in ("cartridge.list", "cartridge.search"):
            kind = str(kw.get("kind") or "synth").strip().lower()
            kind = "fx" if kind == "fx" else "synth"
            q = str(kw.get("q") or (" ".join(args) if args else "")).strip()
            family = str(kw.get("family") or "").strip().lower()
            origin = str(kw.get("origin") or "").strip().lower()
            fav_only = _as_bool(kw.get("fav"), False)
            rec_only = _as_bool(kw.get("recent"), False)
            sim_to = str(kw.get("similar") or "").strip()

            store = self._cartridge_library_store()
            entries = scan_cartridge_index(kind)
            matched = search_cartridge_entries(
                entries,
                query=q,
                family=family,
                origin=origin,
                favorites_only=fav_only,
                recent_only=rec_only,
                similar_to=sim_to,
                library_store=store,
            )
            favs = store.favorites_set(kind)
            items = [
                e.to_dict(is_favorite=(e.id in favs), cached_fp=store.get_fingerprint(e.wasm_sha256))
                for e in matched
            ]
            data = {
                "kind": kind,
                "total": len(entries),
                "count": len(items),
                "items": items,
            }
            return (
                f"{len(items)}/{len(entries)} {kind} cartridges",
                data,
                False,
                format_command("cartridge.list", kind=kind, q=q or None, family=family or None),
            )

        if v == "cartridge.fav":
            if len(args) < 1:
                raise ValueError("Usage: cartridge.fav <cartridge_id> [kind=synth|fx] [state=toggle|on|off]")
            cid = args[0].strip()
            kind = "fx" if str(kw.get("kind") or "synth").strip().lower() == "fx" else "synth"
            state = str(kw.get("state") or "toggle").strip().lower()
            store = self._cartridge_library_store()
            if state in ("on", "true", "1", "yes"):
                now_fav = store.set_favorite(cid, True, kind)
            elif state in ("off", "false", "0", "no"):
                now_fav = store.set_favorite(cid, False, kind)
            else:
                now_fav = store.toggle_favorite(cid, kind)
            return (
                f"{'★ Favorited' if now_fav else '☆ Unfavorited'} {cid}",
                {"id": cid, "kind": kind, "favorite": now_fav},
                False,
                format_command("cartridge.fav", cid, kind=kind, state="on" if now_fav else "off"),
            )

        if v == "cartridge.similar":
            if len(args) < 1:
                raise ValueError("Usage: cartridge.similar <cartridge_id> [kind=synth|fx] [limit=8]")
            cid = args[0].strip()
            kind = "fx" if str(kw.get("kind") or "synth").strip().lower() == "fx" else "synth"
            limit = max(1, min(32, int(kw.get("limit") or "8")))
            store = self._cartridge_library_store()
            entries = scan_cartridge_index(kind)
            target = next((e for e in entries if e.id == cid), None)
            if target is None:
                raise LookupError(f"Cartridge `{cid}` not found in {kind} index")
            sim = find_similar_entries(target, entries, library_store=store, top_k=limit)
            favs = store.favorites_set(kind)
            items = [
                {
                    **e.to_dict(is_favorite=(e.id in favs), cached_fp=store.get_fingerprint(e.wasm_sha256)),
                    "similarity": score,
                }
                for e, score in sim
            ]
            return (
                f"{len(items)} cartridges similar to {target.name}",
                {"target_id": target.id, "kind": kind, "items": items},
                False,
                format_command("cartridge.similar", cid, kind=kind, limit=limit),
            )

        if v == "cartridge.index":
            kind = "fx" if str(kw.get("kind") or "synth").strip().lower() == "fx" else "synth"
            target_id = str(kw.get("id") or (args[0] if args else "")).strip()
            store = self._cartridge_library_store()
            entries = scan_cartridge_index(kind)
            todo = [e for e in entries if (not target_id or e.id == target_id)]
            if target_id and not todo:
                raise LookupError(f"Cartridge `{target_id}` not found in {kind} index")
            indexed: list[dict[str, Any]] = []
            for e in todo:
                fp = index_cartridge_fingerprint(e, library_store=store)
                indexed.append({"id": e.id, "fingerprint": fp.to_dict()})
            return (
                f"Indexed audio fingerprints for {len(indexed)} {kind} cartridge(s)",
                {"kind": kind, "indexed": indexed},
                False,
                format_command("cartridge.index", kind=kind, id=target_id or None),
            )

        return None
