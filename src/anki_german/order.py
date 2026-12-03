"""Cycle-safe topological prerequisite planner producing frozen data/plan_5000.json."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
from typing import Any, Literal

from wordfreq import zipf_frequency

from anki_german.compounds import WordAnalysis, _resolve_missing_wiki_entry
from anki_german.vocab import LexiconEntry, make_lexicon_entry_from_wiki
from anki_german.wiktionary import WiktionaryIndex

ItemOrigin = Literal["core", "pulled_forward", "added_missing"]


@dataclass
class BrokenCycle:
    dropped_from: str  # canonical_key of less-frequent word whose prereq edge was dropped
    dropped_to: str  # canonical_key of prereq dropped
    dropped_from_lemma: str
    dropped_to_lemma: str
    dropped_from_rank: int | None
    dropped_to_rank: int | None
    cycle_keys: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BrokenCycle:
        return cls(**d)


@dataclass
class PlannedItem:
    position: int  # 1-based sequential queue position (unique sort key 0001..N)
    canonical_key: str
    lemma: str
    pos: str
    disambiguator: str
    origin: ItemOrigin
    freq_rank: int | None  # 1..5000 for core/pulled_forward, None for added_missing
    zipf: float
    display_word: str
    tts_word: str
    word_sub: str
    ipa: str
    glosses: list[str]
    morph: dict[str, Any]
    grammar_html: str
    etymology_text: str
    make_prod: bool
    kind: str  # compound | derivation | simple
    template_name: str
    lexical_parts: list[dict[str, Any]] = field(default_factory=list)
    bound_affixes: list[str] = field(default_factory=list)
    linking: list[str] = field(default_factory=list)
    prereq_keys: list[str] = field(default_factory=list)  # Final non-cyclic DAG prereq keys
    needed_for: list[str] = field(default_factory=list)  # Compounds/derivations that depend on this item

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PlannedItem:
        return cls(**d)


@dataclass
class PlanBundle:
    items: list[PlannedItem]
    broken_cycles: list[BrokenCycle] = field(default_factory=list)
    depth_capped_edges: list[dict[str, Any]] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    def save(self, path: str | Path) -> None:
        out = Path(path)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "meta": self.meta,
            "broken_cycles": [c.to_dict() for c in self.broken_cycles],
            "depth_capped_edges": self.depth_capped_edges,
            "items": [it.to_dict() for it in self.items],
        }
        tmp = out.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(out)

    @classmethod
    def load(cls, path: str | Path) -> PlanBundle:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            items=[PlannedItem.from_dict(x) for x in data["items"]],
            broken_cycles=[BrokenCycle.from_dict(c) for c in data.get("broken_cycles", [])],
            depth_capped_edges=data.get("depth_capped_edges", []),
            meta=data.get("meta", {}),
        )


def _find_one_cycle(
    nodes_ordered: list[str],
    deps: dict[str, list[str]],
) -> list[str] | None:
    """Deterministic DFS to find one directed cycle [u0, u1, ..., uk-1] where ui -> u_{(i+1)%k}."""
    state: dict[str, int] = {}  # 0=unvisited, 1=visiting, 2=done
    path: list[str] = []
    pos_in_path: dict[str, int] = {}

    for start in nodes_ordered:
        if state.get(start, 0) != 0:
            continue
        # Iterative DFS to avoid recursion limit on deep graphs
        stack: list[tuple[str, int]] = [(start, 0)]
        state[start] = 1
        pos_in_path[start] = len(path)
        path.append(start)

        while stack:
            u, idx = stack[-1]
            nbrs = deps.get(u, [])
            if idx < len(nbrs):
                stack[-1] = (u, idx + 1)
                v = nbrs[idx]
                st = state.get(v, 0)
                if st == 1:
                    # Cycle found: path[pos_in_path[v]:]
                    return path[pos_in_path[v] :]
                if st == 0 and v in deps:
                    state[v] = 1
                    pos_in_path[v] = len(path)
                    path.append(v)
                    stack.append((v, 0))
            else:
                stack.pop()
                path.pop()
                del pos_in_path[u]
                state[u] = 2

    return None


def _break_cycles(
    entries_by_key: dict[str, LexiconEntry],
    deps: dict[str, list[str]],
) -> list[BrokenCycle]:
    """Detect all etymology cycles and deterministically break each by dropping the edge on the less-frequent word."""
    broken: list[BrokenCycle] = []

    def freq_sort_key(k: str) -> tuple[int, float, str]:
        e = entries_by_key[k]
        # Higher tuple = LESS frequent (rank=None treated as 10**9)
        r = e.rank if (e.rank is not None and e.rank > 0) else 10**9
        return (r, -e.zipf, k)

    nodes_ordered = sorted(entries_by_key.keys(), key=freq_sort_key)

    while True:
        cycle = _find_one_cycle(nodes_ordered, deps)
        if cycle is None:
            break
        # Pick the LEAST frequent word in the cycle to drop its outgoing prerequisite edge
        worst_idx = max(range(len(cycle)), key=lambda i: freq_sort_key(cycle[i]))
        u = cycle[worst_idx]
        v = cycle[(worst_idx + 1) % len(cycle)]
        if v in deps.get(u, []):
            deps[u] = [x for x in deps[u] if x != v]
        eu = entries_by_key[u]
        ev = entries_by_key[v]
        broken.append(
            BrokenCycle(
                dropped_from=u,
                dropped_to=v,
                dropped_from_lemma=eu.lemma,
                dropped_to_lemma=ev.lemma,
                dropped_from_rank=eu.rank if eu.rank and eu.rank > 0 else None,
                dropped_to_rank=ev.rank if ev.rank and ev.rank > 0 else None,
                cycle_keys=list(cycle),
            )
        )

    return broken


def _dag_depth(
    key: str,
    deps: dict[str, list[str]],
    memo: dict[str, int],
) -> int:
    if key in memo:
        return memo[key]
    nbrs = deps.get(key, [])
    if not nbrs:
        memo[key] = 0
        return 0
    d = 1 + max(_dag_depth(v, deps, memo) for v in nbrs)
    memo[key] = d
    return d


def build_clean_plan(
    lexicon: list[LexiconEntry],
    analyses: list[WordAnalysis],
    wiki: WiktionaryIndex,
    *,
    include_derivations: bool = True,
    early_rank_cutoff: int = 300,
    early_max_depth: int = 2,
    lead_gap: int = 80,
    a1_floor: int = 100,
    output_path: Path | None = None,
) -> PlanBundle:
    """Build a verified, cycle-free, topologically ordered queue and freeze it to JSON."""
    entries_by_key: dict[str, LexiconEntry] = {e.canonical_key: e for e in lexicon}
    analyses_by_key: dict[str, WordAnalysis] = {a.canonical_key: a for a in analyses}
    core_keys: set[str] = set(entries_by_key.keys())

    # Step 1: Synthesize all missing modern roots with full Wiktionary v2 morphology
    # (Synthesized roots do NOT recursively synthesize further unknown roots to avoid runaway bloat,
    #  keeping the deck tightly grounded around the 5,000-word core + its direct missing roots.)
    for a in analyses:
        should_expand = a.kind == "compound" or (include_derivations and a.kind == "derivation")
        if not should_expand or a.prereq_blocked_reason:
            continue
        for p in a.active_prereq_parts:
            if p.status != "missing":
                continue
            if p.canonical_key in entries_by_key:
                continue
            w_entry = _resolve_missing_wiki_entry(p.part, wiki)
            if w_entry is None:
                continue
            synth_entry = make_lexicon_entry_from_wiki(
                w_entry,
                rank=0,  # 0 marks synthesized root (freq_rank=None in PlannedItem)
                zipf=zipf_frequency(w_entry.word.lower(), "de"),
                score=0.0,
            )
            # Align canonical_key with what PartCheck stored without overwriting existing core entries
            if synth_entry.canonical_key not in entries_by_key:
                entries_by_key[synth_entry.canonical_key] = synth_entry
            if p.canonical_key != synth_entry.canonical_key:
                p.canonical_key = synth_entry.canonical_key
            analyses_by_key.setdefault(
                synth_entry.canonical_key,
                WordAnalysis(
                    canonical_key=synth_entry.canonical_key,
                    lemma=synth_entry.lemma,
                    pos=synth_entry.pos,
                    disambiguator=synth_entry.disambiguator,
                    rank=None,
                    kind="simple",
                    etymology_text=synth_entry.etymology_text,
                ),
            )

    # Step 2: Build the full prerequisite dependency graph over EVERY active in-plan lexical part
    # (including "ahead", "behind", and "missing"!) so pulled-forward chains never invert an "ahead" part!
    deps: dict[str, list[str]] = {k: [] for k in entries_by_key}
    for k, a in analyses_by_key.items():
        should_expand = a.kind == "compound" or (include_derivations and a.kind == "derivation")
        if not should_expand or a.prereq_blocked_reason:
            continue
        seen_p: set[str] = set()
        for p in a.active_prereq_parts:
            pk = p.canonical_key
            if pk and pk != k and pk in entries_by_key and pk not in seen_p:
                seen_p.add(pk)
                deps[k].append(pk)

    # Step 3: Detect and deterministically break all etymology cycles BEFORE topological emission
    broken_cycles = _break_cycles(entries_by_key, deps)

    # Step 4: Protect early A1 ramp (first `early_rank_cutoff` ranks):
    # Cap pull-forward recursion depth to <= early_max_depth by trimming deep pull-forward edges
    # only if an early-rank word would pull a behind/missing chain deeper than `early_max_depth`.
    depth_capped_edges: list[dict[str, Any]] = []
    depth_memo: dict[str, int] = {}
    for e in sorted(lexicon, key=lambda x: x.rank):
        if e.rank > early_rank_cutoff:
            break
        k = e.canonical_key
        kept_deps: list[str] = []
        for pk in deps.get(k, []):
            pe = entries_by_key[pk]
            # If prerequisite is already naturally earlier in rank, it doesn't pull forward
            if pe.rank and pe.rank < e.rank:
                kept_deps.append(pk)
                continue
            # Check transitive pull-forward depth from pk
            sub_depth = 1 + _dag_depth(pk, deps, depth_memo)
            if sub_depth > early_max_depth:
                depth_capped_edges.append(
                    {
                        "parent_key": k,
                        "parent_lemma": e.lemma,
                        "parent_rank": e.rank,
                        "prereq_key": pk,
                        "prereq_lemma": pe.lemma,
                        "prereq_rank": pe.rank or None,
                        "chain_depth": sub_depth,
                    }
                )
            else:
                kept_deps.append(pk)
        if len(kept_deps) != len(deps.get(k, [])):
            deps[k] = kept_deps
            depth_memo.clear()

    # Prune any synthesized roots that lost all dependents after cycle-breaking or depth-capping
    active_prereqs = {pk for pks in deps.values() for pk in pks}
    orphaned_synth = [k for k in list(entries_by_key) if k not in core_keys and k not in active_prereqs]
    for ok_key in orphaned_synth:
        entries_by_key.pop(ok_key, None)
        analyses_by_key.pop(ok_key, None)
        deps.pop(ok_key, None)

    # Step 5: Spaced lead-time topological emission (Kahn's priority-queue sort).
    # Propagate deadlines backwards from dependents to prerequisites so each useful root
    # arrives roughly `lead_gap` cards (~4-5 days at 15-20 new/day) before its compound,
    # while keeping the first `a1_floor` basic glue words untouched.
    import heapq

    dependents: dict[str, list[str]] = {k: [] for k in entries_by_key}
    in_deg: dict[str, int] = {k: 0 for k in entries_by_key}
    for k, prereqs in deps.items():
        for pk in prereqs:
            if pk in entries_by_key:
                dependents[pk].append(k)
                in_deg[k] += 1

    # First obtain any valid topological order so we can propagate deadlines in reverse topo order
    topo_q = [k for k, d in in_deg.items() if d == 0]
    tmp_deg = dict(in_deg)
    topo_order: list[str] = []
    while topo_q:
        u = topo_q.pop()
        topo_order.append(u)
        for v in dependents[u]:
            tmp_deg[v] -= 1
            if tmp_deg[v] == 0:
                topo_q.append(v)

    eff_rank: dict[str, float] = {
        k: float(e.rank if (e.rank and e.rank > 0) else 10**6)
        for k, e in entries_by_key.items()
    }
    promoted_by_lead: set[str] = set()
    for u in reversed(topo_order):
        u_eff = eff_rank[u]
        for pk in deps.get(u, []):
            if pk not in eff_rank:
                continue
            target = max(float(a1_floor), u_eff - float(lead_gap))
            if target < eff_rank[pk]:
                eff_rank[pk] = target
                if pk in core_keys:
                    promoted_by_lead.add(pk)

    def _pri(k: str) -> tuple[float, int, str]:
        e = entries_by_key[k]
        orig = e.rank if (e.rank and e.rank > 0) else 10**6
        return (eff_rank[k], orig, k)

    heap: list[tuple[tuple[float, int, str], str]] = [
        (_pri(k), k) for k, d in in_deg.items() if d == 0
    ]
    heapq.heapify(heap)
    rem_deg = dict(in_deg)
    ordered_keys: list[str] = []
    while heap:
        _, u = heapq.heappop(heap)
        ordered_keys.append(u)
        for v in dependents[u]:
            rem_deg[v] -= 1
            if rem_deg[v] == 0:
                heapq.heappush(heap, (_pri(v), v))

    if len(ordered_keys) != len(entries_by_key):
        missing_n = len(entries_by_key) - len(ordered_keys)
        raise RuntimeError(f"Topological sort dropped {missing_n} nodes due to remaining cycle")

    ordered: list[PlannedItem] = []
    for idx, key in enumerate(ordered_keys, start=1):
        e = entries_by_key[key]
        a = analyses_by_key[key]
        prereqs = sorted(
            deps.get(key, []),
            key=lambda pk: (
                entries_by_key[pk].rank if (entries_by_key[pk].rank and entries_by_key[pk].rank > 0) else 10**9,
                -entries_by_key[pk].zipf,
                pk,
            ),
        )
        origin: ItemOrigin
        if key not in core_keys:
            origin = "added_missing"
        elif key in promoted_by_lead:
            origin = "pulled_forward"
        else:
            origin = "core"

        ordered.append(
            PlannedItem(
                position=idx,
                canonical_key=e.canonical_key,
                lemma=e.lemma,
                pos=e.pos,
                disambiguator=e.disambiguator,
                origin=origin,
                freq_rank=e.rank if (e.rank and e.rank > 0) else None,
                zipf=e.zipf,
                display_word=e.display_word,
                tts_word=e.tts_word,
                word_sub=e.word_sub,
                ipa=e.ipa,
                glosses=e.glosses,
                morph=e.morph,
                grammar_html=e.grammar_html,
                etymology_text=e.etymology_text,
                make_prod=e.make_prod,
                kind=a.kind,
                template_name=a.template_name,
                lexical_parts=[p.to_dict() for p in a.lexical_parts],
                bound_affixes=list(a.bound_affixes),
                linking=list(a.linking),
                prereq_keys=list(prereqs),
                needed_for=[],
            )
        )

    # Back-populate needed_for cleanly for pulled_forward & added_missing roots
    by_key_item = {it.canonical_key: it for it in ordered}
    for it in ordered:
        label = f"{it.lemma} (#{it.freq_rank})" if it.freq_rank else it.lemma
        for pk in it.prereq_keys:
            parent_item = by_key_item.get(pk)
            if parent_item is not None and label not in parent_item.needed_for:
                if parent_item.origin in {"pulled_forward", "added_missing"}:
                    parent_item.needed_for.append(label)

    # Trim needed_for display list to at most 3 representative compounds
    for it in ordered:
        if len(it.needed_for) > 3:
            extra = len(it.needed_for) - 3
            it.needed_for = it.needed_for[:3] + [f"+{extra} more"]

    meta = {
        "core_count": sum(1 for x in ordered if x.origin in {"core", "pulled_forward"}),
        "pulled_forward_count": sum(1 for x in ordered if x.origin == "pulled_forward"),
        "added_missing_count": sum(1 for x in ordered if x.origin == "added_missing"),
        "total_count": len(ordered),
        "broken_cycle_count": len(broken_cycles),
        "depth_capped_count": len(depth_capped_edges),
        "lead_gap": lead_gap,
        "a1_floor": a1_floor,
        "include_derivations": include_derivations,
    }

    bundle = PlanBundle(
        items=ordered,
        broken_cycles=broken_cycles,
        depth_capped_edges=depth_capped_edges,
        meta=meta,
    )

    ok, violations = verify_order_invariants(bundle)
    if not ok:
        raise RuntimeError(f"Plan failed ordering invariants ({len(violations)} violations): {violations[:5]}")

    if output_path is not None:
        bundle.save(output_path)

    return bundle


def verify_order_invariants(bundle: PlanBundle) -> tuple[bool, list[str]]:
    """Assert that EVERY in-plan non-cyclic lexical part (including 'ahead', 'behind', 'missing')
    appears strictly before its dependent compound/derivation.
    """
    pos_by_key = {item.canonical_key: item.position for item in bundle.items}
    broken_edges = {(c.dropped_from, c.dropped_to) for c in bundle.broken_cycles}
    capped_edges = {(d["parent_key"], d["prereq_key"]) for d in bundle.depth_capped_edges}
    violations: list[str] = []

    for item in bundle.items:
        # 1. Check all DAG prereq_keys
        for pk in item.prereq_keys:
            p_pos = pos_by_key.get(pk)
            if p_pos is None:
                violations.append(f"{item.canonical_key} (pos {item.position}): missing prereq {pk}")
            elif p_pos >= item.position:
                violations.append(
                    f"{item.canonical_key} (pos {item.position}): prereq {pk} at pos {p_pos} (not ahead!)"
                )

        # 2. Independently cross-check EVERY in-plan active lexical_part (including "ahead"!)
        include_derivations = bundle.meta.get("include_derivations", True)
        checked_kinds = {"compound", "derivation"} if include_derivations else {"compound"}
        if item.kind in checked_kinds:
            for p in item.lexical_parts:
                status = p.get("status", "")
                pk = p.get("canonical_key", "")
                if status not in {"ahead", "behind", "missing"} or not pk or pk == item.canonical_key:
                    continue
                if (item.canonical_key, pk) in broken_edges or (item.canonical_key, pk) in capped_edges:
                    continue
                p_pos = pos_by_key.get(pk)
                if p_pos is None:
                    violations.append(
                        f"{item.canonical_key} (pos {item.position}): active part {pk} ({status}) absent from plan"
                    )
                elif p_pos >= item.position:
                    violations.append(
                        f"{item.canonical_key} (pos {item.position}): active part {pk} ({status}) at pos {p_pos} >= {item.position}"
                    )

    return (len(violations) == 0), violations
