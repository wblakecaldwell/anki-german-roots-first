"""Cycle-safe topological prerequisite planner producing frozen data/plan_5000.json."""

from __future__ import annotations

import heapq
import json
import re
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Literal

from wordfreq import zipf_frequency

from anki_german.compounds import (
    _ROOT_GLOSS_OVERRIDES,
    MAX_PROMOTABLE_LEMMA_RANK,
    WordAnalysis,
    _resolve_missing_wiki_entry,
    analyze_entry,
)
from anki_german.store import (
    ORDER_SCHEMA_VERSION,
    BrokenCycleEdge,
    DeckOrder,
    DepthCappedEdge,
    OrderEntry,
    OrderPolicy,
    OrderSignOff,
    SchedulingOverrides,
)
from anki_german.vocab import LexiconEntry, make_lexicon_entry_from_wiki
from anki_german.wiktionary import WiktionaryIndex

_NEEDED_FOR_RE = re.compile(r"^(.+?)\s*\(#(\d+)\)$")
_EXCLUDED_PART_STATUSES = frozenset(
    {"skipped_low_freq", "skipped_opaque", "archaic_or_bound"}
)

ItemOrigin = Literal["core", "pulled_forward", "added_missing"]


@dataclass
class BrokenCycle:
    dropped_from: (
        str  # canonical_key of less-frequent word whose prereq edge was dropped
    )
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
    prereq_keys: list[str] = field(
        default_factory=list
    )  # Final non-cyclic DAG prereq keys
    needed_for: list[str] = field(
        default_factory=list
    )  # Compounds/derivations that depend on this item
    lemma_rank: int | None = (
        None  # Case-preserving folded lemma rank (required for added_missing -> deck/order.yaml)
    )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> PlannedItem:
        data = dict(d)
        data.setdefault("lemma_rank", None)
        return cls(**data)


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
        tmp.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        tmp.replace(out)

    @classmethod
    def load(cls, path: str | Path) -> PlanBundle:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls(
            items=[PlannedItem.from_dict(x) for x in data["items"]],
            broken_cycles=[
                BrokenCycle.from_dict(c) for c in data.get("broken_cycles", [])
            ],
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


def _cap_node_depth(
    key: str,
    entries_by_key: dict[str, LexiconEntry],
    deps: dict[str, list[str]],
    *,
    max_depth: int,
    reason: str,
    depth_capped_edges: list[dict[str, Any]],
) -> bool:
    """Drop outgoing edges from `key` that cause its DAG depth to exceed `max_depth`."""
    e = entries_by_key[key]
    depth_memo: dict[str, int] = {}
    kept: list[str] = []
    changed = False
    for pk in deps.get(key, []):
        pe = entries_by_key[pk]
        sub_depth = 1 + _dag_depth(pk, deps, depth_memo)
        if sub_depth > max_depth:
            changed = True
            depth_capped_edges.append(
                {
                    "from": key,
                    "dropped_prereq": pk,
                    "reason": reason,
                    "parent_key": key,
                    "parent_lemma": e.lemma,
                    "parent_rank": e.rank or None,
                    "prereq_key": pk,
                    "prereq_lemma": pe.lemma,
                    "prereq_rank": pe.rank or None,
                    "chain_depth": sub_depth,
                }
            )
        else:
            kept.append(pk)
    if changed:
        deps[key] = kept
    return changed


def _prune_orphaned_added_roots(
    entries_by_key: dict[str, LexiconEntry],
    analyses_by_key: dict[str, WordAnalysis],
    deps: dict[str, list[str]],
    core_keys: set[str],
) -> None:
    """Iteratively remove any synthesized Added Roots that have zero remaining dependents."""
    while True:
        active_prereqs = {pk for pks in deps.values() for pk in pks}
        orphaned = [
            k
            for k in list(entries_by_key)
            if k not in core_keys and k not in active_prereqs
        ]
        if not orphaned:
            break
        for ok_key in orphaned:
            entries_by_key.pop(ok_key, None)
            analyses_by_key.pop(ok_key, None)
            deps.pop(ok_key, None)


def _schedule_spaced_order(
    entries_by_key: dict[str, LexiconEntry],
    core_keys: set[str],
    deps: dict[str, list[str]],
    *,
    lead_gap: int,
    a1_floor: int,
) -> tuple[list[str], set[str]]:
    """Position-enforced two-heap cooldown scheduler (F01, ADR-0002).

    Enforces:
      1. Hard A1 Floor lock: positions 1..a1_floor contain ONLY pure origin=='core' nodes.
      2. Strict Lead Time >= lead_gap in BOTH 01 Recognition (recog_pos) and 02 Production (prod_pos)
         for every promoted (`pulled_forward`) and added (`added_missing`) prerequisite root.
      3. Early compounds near #(a1_floor+1)..#(a1_floor+lead_gap) shift past #(a1_floor+lead_gap)
         rather than encroaching on the A1 Floor or shrinking Lead Time.
    """
    n_total = len(entries_by_key)
    dependents: dict[str, list[str]] = {k: [] for k in entries_by_key}
    in_deg: dict[str, int] = {k: 0 for k in entries_by_key}
    for k, prereqs in deps.items():
        for pk in prereqs:
            if pk in entries_by_key:
                dependents[pk].append(k)
                in_deg[k] += 1

    # Deterministic topological order (Kahn's with sorted keys)
    topo_heap = sorted(k for k, d in in_deg.items() if d == 0)
    heapq.heapify(topo_heap)
    tmp_deg = dict(in_deg)
    topo_order: list[str] = []
    while topo_heap:
        u = heapq.heappop(topo_heap)
        topo_order.append(u)
        for v in dependents[u]:
            tmp_deg[v] -= 1
            if tmp_deg[v] == 0:
                heapq.heappush(topo_heap, v)

    if len(topo_order) != n_total:
        missing_n = n_total - len(topo_order)
        raise RuntimeError(
            f"Topological sort dropped {missing_n} nodes due to remaining cycle"
        )

    # Compute outgoing chain height (longest path from k to any dependent) for tail-safe clamping
    out_height: dict[str, int] = {k: 0 for k in entries_by_key}
    for u in reversed(topo_order):
        if dependents[u]:
            out_height[u] = 1 + max(out_height[v] for v in dependents[u])

    orig_rank: dict[str, int] = {
        k: (e.rank if (e.rank and e.rank > 0) else 10**6)
        for k, e in entries_by_key.items()
    }
    eff_rank: dict[str, float] = {k: float(r) for k, r in orig_rank.items()}

    # Backward deadline propagation with slight safety cushion against mid-deck/prod drift
    seed_gap = float(lead_gap + max(6, min(16, lead_gap // 8)))
    promoted_by_lead: set[str] = set()

    for u in reversed(topo_order):
        u_eff = eff_rank[u]
        for pk in deps.get(u, []):
            if pk not in eff_rank:
                continue
            # Core words already inside A1 Floor stay pure 'core' (never promoted/pulled!)
            if pk in core_keys and orig_rank[pk] <= a1_floor:
                continue
            raw_target = max(float(a1_floor + 1), u_eff - float(lead_gap))
            seeded_target = max(float(a1_floor + 1), u_eff - seed_gap)
            if pk not in core_keys:
                eff_rank[pk] = min(eff_rank[pk], seeded_target)
            elif raw_target < eff_rank[pk] or orig_rank[pk] >= orig_rank[u]:
                promoted_by_lead.add(pk)
                eff_rank[pk] = min(eff_rank[pk], seeded_target)

    # Tail-safe ceiling: ensure every promoted/added root emits early enough before deck end
    # so cooldown never starves the ready heap even at the very end of the deck.
    non_prod_total = sum(1 for e in entries_by_key.values() if not e.make_prod)
    tail_margin = max(12, non_prod_total + 6)
    for k in reversed(topo_order):
        if (k not in core_keys or k in promoted_by_lead) and out_height[k] > 0:
            max_tail_rank = float(
                max(
                    a1_floor + 1, n_total - out_height[k] * (lead_gap + 4) - tail_margin
                )
            )
            eff_rank[k] = min(eff_rank[k], max_tail_rank)
        for pk in deps.get(k, []):
            if pk in core_keys and orig_rank[pk] <= a1_floor:
                continue
            if pk not in core_keys or pk in promoted_by_lead:
                target = max(float(a1_floor + 1), eff_rank[k] - seed_gap)
                eff_rank[pk] = min(eff_rank[pk], target)

    # Two-heap cooldown emission enforcing exact Recog + Prod positions
    is_promoted_or_added: set[str] = promoted_by_lead | (
        set(entries_by_key.keys()) - core_keys
    )
    min_recog_pos: dict[str, int] = {
        k: (a1_floor + 1 if k in is_promoted_or_added else 1) for k in entries_by_key
    }
    min_prod_pos: dict[str, int] = {k: 1 for k in entries_by_key}

    def _pri(k: str) -> tuple[float, int, str]:
        return (eff_rank[k], orig_rank[k], k)

    def _is_eligible(k: str, next_recog: int, next_prod: int) -> bool:
        if next_recog < min_recog_pos[k]:
            return False
        return not (entries_by_key[k].make_prod and next_prod < min_prod_pos[k])

    ready_heap: list[tuple[tuple[float, int, str], str]] = []
    cooldown_list: list[str] = []

    for k, d in in_deg.items():
        if d == 0:
            if _is_eligible(k, 1, 1):
                heapq.heappush(ready_heap, (_pri(k), k))
            else:
                cooldown_list.append(k)

    rem_deg = dict(in_deg)
    ordered_keys: list[str] = []
    next_recog = 1
    next_prod = 1

    while len(ordered_keys) < n_total:
        # Release any cooldown nodes now eligible at (next_recog, next_prod)
        if cooldown_list:
            still_cooling: list[str] = []
            for k in cooldown_list:
                if _is_eligible(k, next_recog, next_prod):
                    heapq.heappush(ready_heap, (_pri(k), k))
                else:
                    still_cooling.append(k)
            cooldown_list = still_cooling

        if ready_heap:
            _, u = heapq.heappop(ready_heap)
        elif cooldown_list:
            # Tiny synthetic deck fallback (N < lead_gap): pop earliest-due cooldown node deterministically
            cooldown_list.sort(
                key=lambda k: (min_recog_pos[k], min_prod_pos[k], _pri(k))
            )
            u = cooldown_list.pop(0)
        else:
            raise RuntimeError(
                "Scheduler stalled unexpectedly before emitting all nodes"
            )

        ordered_keys.append(u)
        u_recog_pos = next_recog
        u_prod_pos = next_prod
        u_make_prod = entries_by_key[u].make_prod
        next_recog += 1
        if u_make_prod:
            next_prod += 1

        u_needs_lead = u in is_promoted_or_added
        for v in dependents[u]:
            if u_needs_lead:
                min_recog_pos[v] = max(min_recog_pos[v], u_recog_pos + lead_gap)
                if u_make_prod and entries_by_key[v].make_prod:
                    min_prod_pos[v] = max(min_prod_pos[v], u_prod_pos + lead_gap)
            rem_deg[v] -= 1
            if rem_deg[v] == 0:
                if _is_eligible(v, next_recog, next_prod):
                    heapq.heappush(ready_heap, (_pri(v), v))
                else:
                    cooldown_list.append(v)

    return ordered_keys, promoted_by_lead


def build_clean_plan(
    lexicon: list[LexiconEntry],
    analyses: list[WordAnalysis],
    wiki: WiktionaryIndex,
    *,
    include_derivations: bool = True,
    early_rank_cutoff: int = 300,
    early_max_depth: int = 2,
    max_depth_deck: int = 3,
    lead_gap: int = 80,
    a1_floor: int = 100,
    lemma_ranks: Mapping[str, int] | None = None,
    max_root_rank: int = MAX_PROMOTABLE_LEMMA_RANK,
    output_path: Path | None = None,
) -> PlanBundle:
    """Build a verified, cycle-free, topologically ordered queue and freeze it to JSON."""
    entries_by_key: dict[str, LexiconEntry] = {e.canonical_key: e for e in lexicon}
    analyses_by_key: dict[str, WordAnalysis] = {a.canonical_key: a for a in analyses}
    core_keys: set[str] = set(entries_by_key.keys())

    # Step 1: Recursively synthesize and analyze all Promotable Added Roots (F02, REQ-ROOT-05)
    # Uses a fixed-point worklist loop under the EXACT same Promotable Root filter as Core Entries!
    lex_by_exact: dict[str, list[LexiconEntry]] = {}
    for e in lexicon:
        lex_by_exact.setdefault(e.lemma, []).append(e)

    added_lemma_rank: dict[str, int | None] = {}
    worklist: list[WordAnalysis] = list(analyses)
    processed_analysis_keys: set[str] = set()

    while worklist:
        a = worklist.pop(0)
        if a.canonical_key in processed_analysis_keys:
            continue
        processed_analysis_keys.add(a.canonical_key)

        should_expand = a.kind == "compound" or (
            include_derivations and a.kind == "derivation"
        )
        if not should_expand or a.prereq_blocked_reason:
            continue
        for p in a.active_prereq_parts:
            if p.status != "missing":
                continue
            if p.canonical_key in entries_by_key:
                continue
            w_entry = _resolve_missing_wiki_entry(
                p.part,
                wiki,
                parent_lemma=a.lemma,
                gloss_hint=p.part_gloss,
            )
            if w_entry is None:
                continue
            synth_entry = make_lexicon_entry_from_wiki(
                w_entry,
                rank=0,  # 0 marks synthesized root (freq_rank=None in PlannedItem)
                zipf=zipf_frequency(w_entry.word.lower(), "de"),
                score=0.0,
            )
            # Apply curated gloss overrides (e.g., wandeln -> modern "to change, transform"; Schirm -> "umbrella; screen, shield")
            gloss_override = _ROOT_GLOSS_OVERRIDES.get(synth_entry.lemma)
            if gloss_override and (
                not synth_entry.glosses
                or synth_entry.glosses[0].lower() != gloss_override.lower()
            ):
                synth_entry.glosses = [gloss_override] + [
                    g
                    for g in synth_entry.glosses
                    if g.lower() != gloss_override.lower()
                ]

            if synth_entry.canonical_key not in entries_by_key:
                entries_by_key[synth_entry.canonical_key] = synth_entry
                lex_by_exact.setdefault(synth_entry.lemma, []).append(synth_entry)
                lr = (
                    p.lemma_rank
                    if p.lemma_rank is not None
                    else (
                        lemma_ranks.get(synth_entry.lemma)
                        if lemma_ranks is not None
                        else None
                    )
                )
                added_lemma_rank[synth_entry.canonical_key] = lr
            if p.canonical_key != synth_entry.canonical_key:
                p.canonical_key = synth_entry.canonical_key
            if synth_entry.canonical_key not in analyses_by_key:
                # Recursively analyze the newly added Promotable Root (F02)!
                sub_analysis = analyze_entry(
                    synth_entry,
                    lex_by_exact,
                    wiki,
                    lemma_ranks=lemma_ranks,
                    max_root_rank=max_root_rank,
                )
                analyses_by_key[synth_entry.canonical_key] = sub_analysis
                worklist.append(sub_analysis)

    # Step 2: Build the full prerequisite dependency graph over EVERY active in-plan lexical part
    # (including "ahead", "behind", and "missing"!) so pulled-forward chains never invert an "ahead" part!
    deps: dict[str, list[str]] = {k: [] for k in entries_by_key}
    for k, a in analyses_by_key.items():
        should_expand = a.kind == "compound" or (
            include_derivations and a.kind == "derivation"
        )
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

    # Step 4: Enforce deck-wide DAG depth <= max_depth_deck (F03, REQ-ROOT-06)
    depth_capped_edges: list[dict[str, Any]] = []
    while True:
        depth_memo: dict[str, int] = {}
        over_deck = [
            k
            for k in sorted(
                entries_by_key.keys(),
                key=lambda x: (
                    -_dag_depth(x, deps, depth_memo),
                    entries_by_key[x].rank or 10**9,
                    x,
                ),
            )
            if _dag_depth(k, deps, depth_memo) > max_depth_deck
        ]
        if not over_deck:
            break
        any_changed = False
        for k in over_deck:
            if _cap_node_depth(
                k,
                entries_by_key,
                deps,
                max_depth=max_depth_deck,
                reason=f"max_depth_deck_{max_depth_deck}",
                depth_capped_edges=depth_capped_edges,
            ):
                any_changed = True
                break
        if not any_changed:
            break

    _prune_orphaned_added_roots(entries_by_key, analyses_by_key, deps, core_keys)

    # Step 5: Position-enforced spaced lead-time topological emission (F01, ADR-0002)
    # Iteratively enforce final-position early-ramp depth <= early_max_depth in #(a1_floor+1)..#early_rank_cutoff (F03)
    while True:
        ordered_keys, promoted_by_lead = _schedule_spaced_order(
            entries_by_key,
            core_keys,
            deps,
            lead_gap=lead_gap,
            a1_floor=a1_floor,
        )
        depth_memo = {}
        early_violators = [
            key
            for pos, key in enumerate(ordered_keys, start=1)
            if a1_floor < pos <= early_rank_cutoff
            and _dag_depth(key, deps, depth_memo) > early_max_depth
        ]
        if not early_violators:
            break
        any_changed = False
        for key in early_violators:
            if _cap_node_depth(
                key,
                entries_by_key,
                deps,
                max_depth=early_max_depth,
                reason=f"early_max_depth_{early_max_depth}",
                depth_capped_edges=depth_capped_edges,
            ):
                any_changed = True
        if not any_changed:
            break
        _prune_orphaned_added_roots(entries_by_key, analyses_by_key, deps, core_keys)

    ordered: list[PlannedItem] = []
    for idx, key in enumerate(ordered_keys, start=1):
        e = entries_by_key[key]
        a = analyses_by_key[key]
        prereqs = sorted(
            deps.get(key, []),
            key=lambda pk: (
                entries_by_key[pk].rank
                if (entries_by_key[pk].rank and entries_by_key[pk].rank > 0)
                else 10**9,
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
                lemma_rank=added_lemma_rank.get(key)
                if origin == "added_missing"
                else None,
            )
        )

    # Back-populate needed_for cleanly using exact 1-based emitted queue positions (F16, REQ-CARD-13)
    by_key_item = {it.canonical_key: it for it in ordered}
    for it in ordered:
        label = f"{it.lemma} (#{it.position})"
        for pk in it.prereq_keys:
            parent_item = by_key_item.get(pk)
            if (
                parent_item is not None
                and parent_item.origin in {"pulled_forward", "added_missing"}
                and label not in parent_item.needed_for
            ):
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
        "early_rank_cutoff": early_rank_cutoff,
        "early_max_depth": early_max_depth,
        "max_depth_deck": max_depth_deck,
        "max_root_rank": max_root_rank,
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
        raise RuntimeError(
            f"Plan failed ordering invariants ({len(violations)} violations): {violations[:5]}"
        )

    if output_path is not None:
        bundle.save(output_path)

    return bundle


def plan_bundle_to_deck_order(bundle: PlanBundle) -> DeckOrder:
    """Convert a frozen `PlanBundle` into a canonical `store.DeckOrder` manifest (`deck/order.yaml`)."""
    policy = OrderPolicy(
        a1_floor=int(bundle.meta.get("a1_floor", 100)),
        min_lead_time=int(bundle.meta.get("lead_gap", 80)),
        max_depth_early=int(bundle.meta.get("early_max_depth", 2)),
        max_depth_deck=int(bundle.meta.get("max_depth_deck", 3)),
    )
    order_entries: list[OrderEntry] = []
    for item in bundle.items:
        if item.origin == "added_missing":
            order_entries.append(
                OrderEntry(
                    key=item.canonical_key,
                    origin="added_root",
                    freq_rank=None,
                    lemma_rank=item.lemma_rank,
                )
            )
        else:
            order_entries.append(
                OrderEntry(
                    key=item.canonical_key,
                    origin=item.origin,
                    freq_rank=item.freq_rank,
                    lemma_rank=None,
                )
            )

    broken_edges = [
        BrokenCycleEdge(
            from_key=c.dropped_from,
            dropped_prereq=c.dropped_to,
            reason="cycle_break",
            cycle=list(c.cycle_keys),
        )
        for c in bundle.broken_cycles
    ]
    capped_edges = [
        DepthCappedEdge(
            from_key=str(d.get("from") or d["parent_key"]),
            dropped_prereq=str(d.get("dropped_prereq") or d["prereq_key"]),
            reason=str(d.get("reason", "max_depth")),
        )
        for d in bundle.depth_capped_edges
    ]

    manifest = DeckOrder(
        schema_version=ORDER_SCHEMA_VERSION,
        policy=policy,
        summary=OrderPolicy().to_dict() and None,  # type: ignore[arg-type]
        sign_off=OrderSignOff(),
        scheduling_overrides=SchedulingOverrides(
            broken_cycles=broken_edges,
            depth_capped_edges=capped_edges,
        ),
        order=order_entries,
    )
    manifest.summary = manifest.compute_summary()
    return manifest


def verify_order_invariants(bundle: PlanBundle) -> tuple[bool, list[str]]:
    """Zero-slack invariant verifier for PlanBundle (F01, F02, F03, F15, F16, F18)."""
    a1_floor = int(bundle.meta.get("a1_floor", 100))
    lead_gap = int(bundle.meta.get("lead_gap", 80))
    early_rank_cutoff = int(bundle.meta.get("early_rank_cutoff", 300))
    early_max_depth = int(bundle.meta.get("early_max_depth", 2))
    max_depth_deck = int(bundle.meta.get("max_depth_deck", 3))
    max_root_rank = int(bundle.meta.get("max_root_rank", MAX_PROMOTABLE_LEMMA_RANK))
    include_derivations = bool(bundle.meta.get("include_derivations", True))

    by_key: dict[str, PlannedItem] = {}
    pos_by_key: dict[str, int] = {}
    prod_pos_by_key: dict[str, int] = {}
    broken_edges = {(c.dropped_from, c.dropped_to) for c in bundle.broken_cycles}
    capped_edges = {
        (
            str(d.get("from") or d["parent_key"]),
            str(d.get("dropped_prereq") or d["prereq_key"]),
        )
        for d in bundle.depth_capped_edges
    }
    violations: list[str] = []

    prod_idx = 0
    for expected_pos, item in enumerate(bundle.items, start=1):
        if item.position != expected_pos:
            violations.append(
                f"{item.canonical_key}: non-contiguous position {item.position} != expected {expected_pos}"
            )
        if item.canonical_key in by_key:
            violations.append(f"Duplicate canonical_key in plan: {item.canonical_key}")
        by_key[item.canonical_key] = item
        pos_by_key[item.canonical_key] = item.position
        if item.make_prod:
            prod_idx += 1
            prod_pos_by_key[item.canonical_key] = prod_idx

        # 1. Hard A1 Floor lock (#0001..#a1_floor)
        if item.position <= a1_floor and item.origin in {
            "pulled_forward",
            "added_missing",
        }:
            violations.append(
                f"A1 Floor violation at #{item.position:04d}: {item.canonical_key} has origin={item.origin}"
            )

        # 2. Added Root lemma_rank gate (<= max_root_rank)
        if (
            item.origin == "added_missing"
            and item.lemma_rank is not None
            and (item.lemma_rank < 1 or item.lemma_rank > max_root_rank)
        ):
            violations.append(
                f"Added Root lemma_rank violation: {item.canonical_key} has lemma_rank={item.lemma_rank} > {max_root_rank}"
            )

    deps_map = {item.canonical_key: list(item.prereq_keys) for item in bundle.items}
    depth_memo: dict[str, int] = {}
    dependents_by_pk: dict[str, list[PlannedItem]] = {
        it.canonical_key: [] for it in bundle.items
    }
    checked_kinds = {"compound", "derivation"} if include_derivations else {"compound"}

    for item in bundle.items:
        # 3. DAG prereq_keys topology + strict Lead Time >= lead_gap (Recognition AND Production)
        for pk in item.prereq_keys:
            p_item = by_key.get(pk)
            if p_item is None:
                violations.append(
                    f"{item.canonical_key} (pos {item.position}): missing prereq {pk}"
                )
                continue
            dependents_by_pk[pk].append(item)
            p_pos = p_item.position
            if p_pos >= item.position:
                violations.append(
                    f"{item.canonical_key} (pos {item.position}): prereq {pk} at pos {p_pos} (not ahead!)"
                )
            elif p_item.origin in {"pulled_forward", "added_missing"}:
                recog_lead = item.position - p_pos
                if recog_lead < lead_gap:
                    violations.append(
                        f"Lead Time violation (Recognition): {pk} (#{p_pos}) -> "
                        f"{item.canonical_key} (#{item.position}) has lead {recog_lead} < {lead_gap}"
                    )
                if p_item.make_prod and item.make_prod:
                    prod_lead = (
                        prod_pos_by_key[item.canonical_key] - prod_pos_by_key[pk]
                    )
                    if prod_lead < lead_gap:
                        violations.append(
                            f"Lead Time violation (Production): {pk} (prod #{prod_pos_by_key[pk]}) -> "
                            f"{item.canonical_key} (prod #{prod_pos_by_key[item.canonical_key]}) "
                            f"has lead {prod_lead} < {lead_gap}"
                        )

        # 4. Cross-check EVERY active lexical_part & verify non-blank gloss on Excluded Roots
        for p in item.lexical_parts:
            status = p.get("status", "")
            if status in _EXCLUDED_PART_STATUSES:
                if not str(p.get("part_gloss") or "").strip():
                    violations.append(
                        f"{item.canonical_key} (#{item.position}): Excluded Root {p.get('part')!r} has blank gloss"
                    )
                continue
            if item.kind not in checked_kinds:
                continue
            pk = p.get("canonical_key", "")
            if (
                status not in {"ahead", "behind", "missing"}
                or not pk
                or pk == item.canonical_key
            ):
                continue
            if (item.canonical_key, pk) in broken_edges or (
                item.canonical_key,
                pk,
            ) in capped_edges:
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

        # 5. DAG depth caps (<= early_max_depth in #0101..#0300, <= max_depth_deck deck-wide)
        d = _dag_depth(item.canonical_key, deps_map, depth_memo)
        if a1_floor < item.position <= early_rank_cutoff and d > early_max_depth:
            violations.append(
                f"Early DAG depth violation at #{item.position:04d} ({item.canonical_key}): depth {d} > {early_max_depth}"
            )
        elif d > max_depth_deck:
            violations.append(
                f"Deck DAG depth violation at #{item.position:04d} ({item.canonical_key}): depth {d} > {max_depth_deck}"
            )

    # 6. needed_for (PrerequisiteFor) exact emitted queue position parity (F16)
    for item in bundle.items:
        if not item.needed_for:
            continue
        dep_pos_by_lemma: dict[str, set[int]] = {}
        for dep in dependents_by_pk.get(item.canonical_key, []):
            dep_pos_by_lemma.setdefault(dep.lemma, set()).add(dep.position)
        for lbl in item.needed_for:
            if lbl.startswith("+") and lbl.endswith(" more"):
                continue
            m = _NEEDED_FOR_RE.match(lbl)
            if not m:
                violations.append(
                    f"{item.canonical_key}: malformed needed_for label {lbl!r} (missing emitted position)"
                )
                continue
            dep_lemma, shown_pos = m.group(1), int(m.group(2))
            if shown_pos not in dep_pos_by_lemma.get(dep_lemma, set()):
                violations.append(
                    f"{item.canonical_key}: needed_for label {lbl!r} does not match emitted dependent position"
                )

    return (len(violations) == 0), violations
