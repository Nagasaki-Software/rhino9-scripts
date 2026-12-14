# -*- coding: utf-8 -*-
"""分解図の計算のうち、Rhino を使わない部分。普通の Python でも試せるように分けてある。
座標・向きはどれも (x, y, z) のタプル"""
from collections import deque

MIN_GAP = 20.0     # 部品どうしの間隔の下限（mm）
BOLT_KINDS = ("六角ボルト", "六角ナット", "ガスケット")
DEFAULT_PREFIX = "分解図"


def _add(a, b):
    return tuple(x + y for x, y in zip(a, b))


def _scale(a, k):
    return tuple(x * k for x in a)


def choose_base(n, edges, sizes):
    """動かさない部品：つながっている相手の数が一番多い物。同じなら sizes が大きい物、それも同じなら番号が小さい物"""
    peers = [set() for _ in range(n)]
    for a, b, _, _, _ in edges:
        peers[a].add(b)
        peers[b].add(a)
    return max(range(n), key=lambda i: (len(peers[i]), sizes[i], -i))


def plan_offsets(n, edges, sizes):
    """基準から幅優先でたどり、子は「親の量 ＋ 向き × 間隔」だけ動かす。輪は先にたどり着いた道だけ使う。
    edges = [(a, b, 点, 向き, 間隔), ...]（向きは a から b へ離れる向き）。
    戻り値 (基準, 動かす量の一覧（たどり着けない部品は None）, 使ったつながりの番号の一覧)"""
    if n == 0:
        return None, [], []
    base = choose_base(n, edges, sizes)
    offs = [None] * n
    offs[base] = (0.0, 0.0, 0.0)
    used = []
    todo = deque([base])
    while todo:
        p = todo.popleft()
        for k, (a, b, _, d, gap) in enumerate(edges):
            if p not in (a, b):
                continue
            c, sign = (b, 1.0) if p == a else (a, -1.0)
            if offs[c] is not None:
                continue
            offs[c] = _add(offs[p], _scale(d, sign * max(gap, MIN_GAP)))
            used.append(k)
            todo.append(c)
    return base, offs, used


def bolt_piece_offset(kind, off_a, off_b, u, side, length, gap):
    """ばらしたボルトの組の 1 個の動かす量。u はフランジ a から b への向き。
    side は、その物が付く側（"a" か "b"）。ボルトは頭の側、ナットは当たっている側。
    ガスケットは 2 枚の真ん中、ボルトはさらに外へ「長さ ＋ 間隔」、ナットはさらに外へ「間隔」"""
    gap = max(gap, MIN_GAP)
    if kind == "ガスケット":
        return _scale(_add(off_a, off_b), 0.5)
    base, away = (off_a, _scale(u, -1.0)) if side == "a" else (off_b, u)
    extra = length + gap if kind == "六角ボルト" else gap
    return _add(base, _scale(away, extra))


def part_name(kind, model, size):
    """引出線に書く名前"""
    both = "{} {}".format(kind, size).strip() if size else kind
    if kind in BOLT_KINDS:
        return both
    return model or ("{} {}".format(kind, size).strip() if size else "") or "名前なし"


def label_groups(names):
    """[名前, ...]（部品の順）→ [(書く文字, その名前の部品の番号の一覧), ...]。最初に出てきた順"""
    order, by = [], {}
    for i, nm in enumerate(names):
        if nm not in by:
            by[nm] = []
            order.append(nm)
        by[nm].append(i)
    return [(nm if len(by[nm]) == 1 else "{} × {}".format(nm, len(by[nm])), by[nm]) for nm in order]


def next_name(existing):
    k = 1
    while "{}{}".format(DEFAULT_PREFIX, k) in existing:
        k += 1
    return "{}{}".format(DEFAULT_PREFIX, k)


def safe_filename(text):
    return "".join("_" if ch in '\\/:*?"<>|' else ch for ch in text)


def shifted(p, old_center, new_center):
    """写しが old_center から new_center へ平行に動いた分だけ、点 p をずらす"""
    return tuple(pi + (nw - od) for pi, od, nw in zip(p, old_center, new_center))


def row_lefts(items, gap):
    """一列に並べる名前の左端。items = [(望みの左端, 幅), ...]。
    左端の順に並べ、左の名前の右端 + gap より左に来るものは右へずらす。入れた順で返す"""
    out = [0.0] * len(items)
    right = None
    for i in sorted(range(len(items)), key=lambda k: items[k][0]):
        left, width = items[i]
        if right is not None:
            left = max(left, right + gap)
        out[i] = left
        right = left + width
    return out
