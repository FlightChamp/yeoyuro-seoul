"""
yeoyuro_v2/fast_yen.py — 결과가 똑같은 빠른 Yen k-최단경로 (D-115)
=====================================================================

v1 스코어러(`scripts/09_route_scoring_prototype.py` 의 `_dijkstra`·`_yen`·`_path_cost`)와 **같은 순서·같은
덧셈**으로 계산하므로 반환 경로가 한 글자도 다르지 않다. 바꾼 것은 세 가지뿐이다.

1. **이어 받기** — Yen 의 결과 A 는 K 를 늘려도 앞부분이 그대로다(같은 그래프면 반복이 똑같이 진행된다).
   그래서 K=5 → 10 → 20 처럼 늘릴 때 처음부터 다시 돌지 않고 멈춘 곳에서 이어 간다 (D-097 A2 확대).
2. **가중치 목록 미리 꺼내기** — 노드마다 (다음 노드, 가중치) 묶음을 한 번만 만든다 (dict 조회 줄이기).
   목록 순서는 원래 간선 순서 그대로.
3. **경로 비용 기억** — 후보 B 를 정렬할 때마다 다시 더하던 경로 비용을 경로별로 한 번만 계산한다.
   계산식은 `_path_cost` 그대로(첫 번째로 맞는 간선, 없으면 1e9).

같은 그래프(adj·nodes 내용)에서만 이어 받는다. 그래프가 바뀔 수 있는 곳에서는 새로 만든다 (광역 켬 계산기는
질의 하나 안에서만 재사용).
"""
from __future__ import annotations

import heapq

_INF = float("inf")


class FastYen:
    """한 그래프·한 (출발, 도착, 가중치)에 대한 Yen 상태. take(K) = 원래 `_yen(src, dst, K, weight)` 와 같은 결과."""

    __slots__ = ("adj", "nodes", "src", "dst", "weight", "_w", "_cost", "A", "B", "done", "started")

    def __init__(self, adj: dict, nodes, src, dst, weight: str = "cost"):
        self.adj, self.nodes, self.src, self.dst, self.weight = adj, nodes, src, dst, weight
        self._w: dict = {}            # 노드 → [(다음 노드, 가중치)] (원래 간선 순서)
        self._cost: dict = {}         # tuple(경로) → 경로 비용
        self.A: list = []
        self.B: list = []
        self.done = False
        self.started = False

    # --- 원래 _dijkstra 와 같은 계산
    def _out(self, u):
        lst = self._w.get(u)
        if lst is None:
            w = self.weight
            lst = self._w[u] = [(e["to"], e[w]) for e in self.adj.get(u, [])]
        return lst

    def _dijkstra(self, src, dst, ban_nodes=frozenset(), ban_edges=frozenset()):
        if src not in self.nodes or dst not in self.nodes:
            return None
        dist = {src: 0.0}
        prev = {}
        pq = [(0.0, src)]
        seen = set()
        pop, push, get, out = heapq.heappop, heapq.heappush, dist.get, self._out
        while pq:
            d, u = pop(pq)
            if u in seen:
                continue
            seen.add(u)
            if u == dst:
                break
            for v, w in out(u):
                if v in ban_nodes or (ban_edges and (u, v) in ban_edges):
                    continue
                nd = d + w
                if nd < get(v, _INF):
                    dist[v] = nd
                    prev[v] = u
                    push(pq, (nd, v))
        if dst not in dist:
            return None
        path, cur = [dst], dst
        while cur != src:
            cur = prev[cur]
            path.append(cur)
        return list(reversed(path))

    def _path_cost(self, path) -> float:
        key = tuple(path)
        c = self._cost.get(key)
        if c is None:
            w = self.weight
            tot = 0.0
            for u, v in zip(path, path[1:]):
                e = next((x for x in self.adj[u] if x["to"] == v), None)
                tot += e[w] if e else 1e9
            c = self._cost[key] = tot
        return c

    # --- 원래 _yen 의 반복 한 번 (A 에 하나를 더하거나, 더할 것이 없으면 끝)
    def _step(self) -> None:
        A, B, dst = self.A, self.B, self.dst
        last = A[-1]
        for i in range(len(last) - 1):
            spur = last[i]
            root = last[:i + 1]
            ban_edges = set()
            for p in A:
                if p[:i + 1] == root and len(p) > i + 1:
                    ban_edges.add((p[i], p[i + 1]))
            ban_nodes = set(root[:-1])
            sp = self._dijkstra(spur, dst, ban_nodes, frozenset(ban_edges))
            if sp:
                cand = root[:-1] + sp
                if cand not in A and cand not in B:
                    B.append(cand)
        if not B:
            self.done = True
            return
        B.sort(key=self._path_cost)
        A.append(B.pop(0))

    def take(self, K: int = 5) -> list:
        if not self.started:
            self.started = True
            first = self._dijkstra(self.src, self.dst)
            if not first:
                self.done = True
                return []
            self.A.append(first)
        while len(self.A) < K and not self.done:
            self._step()
        return [list(p) for p in self.A[:K]]


def yen(adj: dict, nodes, src, dst, K: int = 5, weight: str = "cost") -> list:
    """한 번 쓰고 버리는 Yen (원래 `_yen` 과 같은 결과)."""
    return FastYen(adj, nodes, src, dst, weight).take(K)
