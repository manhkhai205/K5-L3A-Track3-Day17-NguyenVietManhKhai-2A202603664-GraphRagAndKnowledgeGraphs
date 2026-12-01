"""Part 6 — GraphRAG: answer by walking the knowledge graph, not by ranking chunks.

    seeds     entities/symbols named in the question  +  pages BM25 likes best
    expand    breadth-first walk up to `hops`, skipping structural edges and hub nodes
    textualize  typed facts  "head -[REL]-> tail  (source; evidence)"  + best chunk per reached page

Global/community summaries (Edge et al., 2024) are a stretch goal; this is the *local* variant.

    python -m kb.graph_rag "Can I use the 3D view together with map mode?"
    python -m kb.graph_rag --related "map mode"
"""
from __future__ import annotations

import argparse
import re
from collections import deque
from functools import lru_cache

from . import llm
from .flat_rag import generate
from .graph_build import canon, load
from .retriever import get_retriever, tokenize

SKIP_RELATIONS = {"IN_SECTION", "NEXT", "MEMBER_OF"}   # structural: they connect everything to everything
HUB_DEGREE = 40                                        # do not expand *through* nodes busier than this
MAX_FACTS = 40
MAX_PAGES = 6


@lru_cache(maxsize=1)
def graph():
    return load()


def _label(g, n: str) -> str:
    return g.nodes[n].get("label", n)


# --------------------------------------------------------------------------- seeds
def seeds(question: str, g=None, k_pages: int = 3) -> list[str]:
    """Return seed node ids for the question, most specific first, no duplicates:
      1. every Symbol / Entity node whose canonical label occurs in the question
         (match whole words; for single-word labels require length >= 4 to avoid noise),
      2. the pages of the top-`k_pages` BM25 chunks for the question ("page:<slug>").
    """
    g = g or graph()
    q_canon = canon(question)
    candidates = []
    for n, d in g.nodes(data=True):
        if d.get("type") in ("Page", "Section", "Object"):
            continue
        lbl = canon(d.get("label", ""))
        if not lbl or (" " not in lbl and len(lbl) < 4):
            continue
        candidates.append((len(lbl), n, lbl))
    candidates.sort(key=lambda x: -x[0])

    out: list[str] = []
    seen: set[str] = set()
    for _, n, lbl in candidates:
        if re.search(rf"(?<![a-z0-9_.]){re.escape(lbl)}(?![a-z0-9_.])", q_canon):
            if n not in seen:
                seen.add(n)
                out.append(n)

    for c in get_retriever().search(question, k_pages):
        pid = f"page:{c['slug']}"
        if pid in g and pid not in seen:
            seen.add(pid)
            out.append(pid)
    return out


# --------------------------------------------------------------------------- expand
def expand(g, start: list[str], hops: int = 2) -> tuple[set[str], list[tuple]]:
    """Breadth-first walk from the seeds over edges in BOTH directions (g.out_edges and
    g.in_edges), up to `hops` steps. Ignore edges whose relation is in SKIP_RELATIONS.
    A node with total degree > HUB_DEGREE may be reached but is not expanded further
    (seeds are always expanded). Returns (visited nodes, list of traversed edges as
    (u, v, data) tuples, each edge once)."""
    seed_set = {n for n in start if n in g}
    visited = set(seed_set)
    q = deque((n, 0) for n in dict.fromkeys(start) if n in g)
    seen_edges: set[tuple] = set()
    edges: list[tuple] = []
    while q:
        n, dist = q.popleft()
        if dist >= hops:
            continue
        if n not in seed_set and g.degree(n) > HUB_DEGREE:
            continue
        for u, v, k, d in list(g.out_edges(n, keys=True, data=True)) + list(g.in_edges(n, keys=True, data=True)):
            if d.get("relation") in SKIP_RELATIONS:
                continue
            if (u, v, k) not in seen_edges:
                seen_edges.add((u, v, k))
                edges.append((u, v, d))
            nb = v if u == n else u
            if nb not in visited:
                visited.add(nb)
                q.append((nb, dist + 1))
    return visited, edges


# --------------------------------------------------------------------------- textualize
def _edge_score(d: dict, question_tokens: set[str], g, u, v) -> float:
    """Prefer semantic (llm) edges and edges whose endpoints share words with the question."""
    words = set(tokenize(_label(g, u) + " " + _label(g, v)))
    return {"llm": 3.0, "derived": 1.0}.get(d.get("layer"), 0.5) + len(words & question_tokens)


def textualize(g, question: str, nodes: set[str], edges: list[tuple]) -> tuple[str, list[str]]:
    """Turn the subgraph into LLM context. Returns (context text, page slugs used).

    * Facts: keep llm-layer and RELATED/LINKS_TO/MENTIONS edges, rank them with _edge_score,
      keep the top MAX_FACTS, one line each:
          Chart.layout -[REQUIRES]-> chart.load   [graph-nexus-api-chart-layout] "evidence..."
      (llm edges carry an evidence quote; other edges just the source slug).
    * Passages: for the reached pages (page:<slug> nodes), rank them by how many kept facts
      cite them, keep MAX_PAGES, and add the best BM25 chunk *from that page* for the question.
      Format passages as "[slug] text" so generate() can cite them.
    """
    q_toks = set(tokenize(question))
    keep_rels = {"RELATED", "LINKS_TO", "MENTIONS"}
    cand = [(u, v, d) for u, v, d in edges if d.get("layer") == "llm" or d.get("relation") in keep_rels]
    cand.sort(key=lambda e: (-_edge_score(e[2], q_toks, g, e[0], e[1]), -float(e[2].get("weight", 0))))

    fact_lines: list[str] = []
    top_edges: list[tuple] = []
    seen_lines: set[str] = set()
    for u, v, d in cand:
        src = d.get("source", "")
        ev = d.get("evidence", "")
        line = f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}   [{src}]"
        if d.get("layer") == "llm" and ev:
            line += f' "{ev}"'
        if line in seen_lines:
            continue
        seen_lines.add(line)
        fact_lines.append(line)
        top_edges.append((u, v, d))
        if len(fact_lines) >= MAX_FACTS:
            break

    cite_counts: dict[str, int] = {}
    for u, v, d in top_edges:
        src = d.get("source", "")
        if src and f"page:{src}" in g:
            cite_counts[src] = cite_counts.get(src, 0) + 1
        for node in (u, v):
            if node.startswith("page:"):
                s = node[5:]
                cite_counts[s] = cite_counts.get(s, 0) + 1

    cand_pages = {n[5:] for n in nodes if n.startswith("page:")} | set(cite_counts)
    ret = get_retriever()
    bm_scores = ret.bm25.scores(tokenize(question))
    best_chunk: dict[str, tuple[float, dict]] = {}
    for idx, ch in enumerate(ret.chunks):
        s = ch["slug"]
        if s in cand_pages:
            sc = bm_scores[idx]
            if s not in best_chunk or sc > best_chunk[s][0]:
                best_chunk[s] = (sc, ch)

    top_pages = sorted(
        cand_pages,
        key=lambda s: (-cite_counts.get(s, 0), -best_chunk.get(s, (-1.0, None))[0], s),
    )[:MAX_PAGES]
    passage_blocks = [f"[{s}] {best_chunk[s][1]['text']}" for s in top_pages if s in best_chunk]

    parts = []
    if fact_lines:
        parts.append("Knowledge graph facts:\n" + "\n".join(fact_lines))
    if passage_blocks:
        parts.append("Source passages:\n" + "\n\n".join(passage_blocks))
    return "\n\n".join(parts), top_pages


# --------------------------------------------------------------------------- answer
def answer(question: str, hops: int = 2, hybrid: bool = False) -> dict:
    """GraphRAG answer. hybrid=True also appends the flat-RAG top-4 chunks (graph + text)."""
    g = graph()
    start = seeds(question, g)
    nodes, edges = expand(g, start, hops)
    context, pages = textualize(g, question, nodes, edges)
    if hybrid:
        extra = [c for c in get_retriever().search(question, 4) if c["slug"] not in pages]
        context += "\n\n" + "\n\n".join(f"[{c['slug']}] {c['text']}" for c in extra)
        pages += list(dict.fromkeys(c["slug"] for c in extra))
    return {"answer": generate(question, context), "pages": pages, "seeds": start[:10],
            "subgraph": {"nodes": len(nodes), "edges": len(edges)},
            "context_tokens": llm.approx_tokens(context)}


def related(entity: str, g=None) -> list[str]:
    """Every semantic (llm-layer) edge touching an entity, for exploration in class."""
    g = g or graph()
    key = canon(entity)
    nodes = [n for n, d in g.nodes(data=True) if canon(d.get("label", "")) == key]
    out = []
    for n in nodes:
        for u, v, d in list(g.out_edges(n, data=True)) + list(g.in_edges(n, data=True)):
            if d.get("layer") == "llm":
                out.append(f"{_label(g, u)} -[{d['relation']}]-> {_label(g, v)}  [{d['source']}]")
    return sorted(set(out))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("question", nargs="*")
    ap.add_argument("--related")
    ap.add_argument("--hybrid", action="store_true")
    args = ap.parse_args()
    if args.related:
        print("\n".join(related(args.related)) or "(no semantic edges: did you build with the LLM layer?)")
    else:
        q = " ".join(args.question) or "Can I use the 3D view together with map mode?"
        out = answer(q, hybrid=args.hybrid)
        print(out["answer"], "\n\npages:", ", ".join(out["pages"]))
        print("seeds:", out["seeds"], "| subgraph:", out["subgraph"])
