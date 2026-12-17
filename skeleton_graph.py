#! python3
# -*- coding: utf-8 -*-
"""配管の中心線の骨組み（点と線のつながり）を作る（iso_drawing.py などから使う部品。ボタンにはしない）

build(parts) で、line_number.parts_in_doc() の形の部品の一覧から、骨組みを作る。
  継手・バルブ：口の位置と向きから中心を出し、中心と各口を線で結ぶ。フランジはガスケットが当たる面を中心にする
  チューブ・管：断面の円の中心をたどって中心線を出し、まっすぐな部分をつないで曲がり点を出す
  つながった口どうしは1つの点にまとめる。チューブ・管の端は、差し込まれた継手の口の点に寄せる
読み取れない部品は骨組みに入れず、failed に番号を入れる。ボルト・ナット・ガスケットは、呼ぶ側で外しておく。
"""
import os
import sys

import rhinoscriptsyntax as rs
from Rhino.Geometry import Point3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_open_ports as cop  # noqa: E402  チューブ・管の分類
import connect_parts as cp  # noqa: E402  口の見つけ方
import line_number as ln  # noqa: E402  口のつながり

GAP = 1.0            # 2本の向きの線が交わるとみなす、いちばん近い所どうしの距離（mm）
OPPOSITE = -0.99     # 2つの口の外向きの内積がこれより小さければ、一直線に向かい合う
INSIDE = 0.5         # チューブ・管の端が、口の面からこれより外に出ていたら、その口には差し込まれていない（mm）
SAME = 0.01          # 同じ点とみなす距離（mm）
STRAIGHT = 0.99996   # 中心線の隣どうしの向きの内積がこれ以上なら、まっすぐ続いている（約 0.5°）
SAMPLES = 4          # 面の1つの区間を、いくつに分けて断面を取るか


def closest_points(p, u, q, v):
    """点 p を通る向き u の線と、点 q を通る向き v の線の、いちばん近い点の組。平行なら None"""
    w = p - q
    a, b, c = cp.dot(u, u), cp.dot(u, v), cp.dot(v, v)
    d, e = cp.dot(u, w), cp.dot(v, w)
    den = a * c - b * b
    if abs(den) < 1e-12:
        return None
    s = (b * e - c * d) / den
    t = (a * e - b * d) / den
    return p + u * s, q + v * t


def meet(p, u, q, v):
    """2本の線が交わる点（いちばん近い点どうしが GAP 以内なら、その真ん中）。交わらなければ None"""
    cps = closest_points(p, u, q, v)
    if cps is None or cps[0].DistanceTo(cps[1]) > GAP:
        return None
    return (cps[0] + cps[1]) / 2.0


def fitting_center(ports):
    """継手・バルブの中心。ports は [(中心, 外向き), ...]。戻り値 (点, "center" か "end")、読み取れなければ None
    口1つ：口の位置（行き止まり）／口2つで一直線：真ん中／口2つで角度：向きの線が交わる点／
    口3つ：一直線に並ぶ2つの口を結ぶ線と、残りの口の向きの線が交わる点／それ以外：None"""
    if len(ports) == 1:
        return Point3d(ports[0][0]), "end"
    if len(ports) == 2:
        (p, u), (q, v) = ports
        if cp.dot(cp.unit(u), cp.unit(v)) < OPPOSITE:
            if cp.planar_dist(p, q, cp.unit(u)) > GAP:
                return None
            return (p + q) / 2.0, "center"
        c = meet(p, u, q, v)
        return (c, "center") if c is not None else None
    if len(ports) == 3:
        for i in range(3):
            for j in range(i + 1, 3):
                if cp.dot(cp.unit(ports[i][1]), cp.unit(ports[j][1])) < OPPOSITE:
                    k = 3 - i - j
                    c = meet(ports[i][0], ports[i][1], ports[k][0], ports[k][1])
                    return (c, "center") if c is not None else None
    return None


def user_text(ids, key):
    return next((v for v in (rs.GetUserText(i, key) for i in ids) if v), "")


def is_tube(ids):
    return any(rs.GetUserText(i, "分類") in cop.SKIP_KINDS for i in ids)


def is_flange(ids):
    return any(rs.GetUserText(i, "分類") == "フランジ" for i in ids)


def is_valve(ids):
    return "バルブ" in user_text(ids, "分類") or "バルブ" in user_text(ids, "型番")


def face_centers(face):
    """管の形の面（片方の向きにだけ閉じた面）の、断面の円の (中心, 半径) を、面の向きに沿って順に。管の形でなければ []"""
    if face.IsPlanar():
        return []
    closed = [face.IsClosed(0), face.IsClosed(1)]
    if closed == [False, True]:
        along = 0   # u が中心線の向き、v が円の向き
    elif closed == [True, False]:
        along = 1
    else:
        return []
    knots = list(face.GetSpanVector(along))
    params = []
    for a, b in zip(knots, knots[1:]):
        params += [a + (b - a) * i / float(SAMPLES) for i in range(SAMPLES)]
    params.append(knots[-1])
    out = []
    for t in params:
        crv = face.IsoCurve(1 - along, t)
        if crv is None:
            continue
        ok, circle = crv.TryGetCircle(cp.circle_tol())
        if ok:
            out.append((circle.Center, circle.Radius))
    return out


def chain(pieces):
    """点の並びの切れ端を、端どうしが近い順につないで1本にする（同じ点は1つにする）"""
    pieces = [p for p in pieces if p]
    if not pieces:
        return []

    def gap_to_others(i, end):
        pt = pieces[i][end]
        return min([pt.DistanceTo(pieces[j][e]) for j in range(len(pieces)) if j != i for e in (0, -1)] or [0.0])

    i0, e0 = max([(i, e) for i in range(len(pieces)) for e in (0, -1)], key=lambda s: gap_to_others(*s))
    line = list(pieces[i0]) if e0 == 0 else list(reversed(pieces[i0]))
    used = {i0}
    while len(used) < len(pieces):
        tail = line[-1]
        j, e = min([(j, e) for j in range(len(pieces)) if j not in used for e in (0, -1)],
                   key=lambda s: tail.DistanceTo(pieces[s[0]][s[1]]))
        line += list(pieces[j]) if e == 0 else list(reversed(pieces[j]))
        used.add(j)
    out = [line[0]]
    for p in line[1:]:
        if p.DistanceTo(out[-1]) > SAME:
            out.append(p)
    return out


def straight_runs(pts):
    """中心線の点の並びから、まっすぐな部分 [(始まり, 終わり), ...]。点が3つ以上まっすぐ並ぶ所だけ（曲がりの中は入らない）"""
    runs, i, n = [], 0, len(pts)
    while i < n - 1:
        d = cp.unit(pts[i + 1] - pts[i])
        j = i + 1
        while (j + 1 < n and cp.dot(cp.unit(pts[j + 1] - pts[j]), d) >= STRAIGHT
               and cp.dot(cp.unit(pts[j + 1] - pts[i]), d) >= STRAIGHT):
            j += 1
        if j - i >= 2:
            runs.append((pts[i], pts[j]))
        i = j
    return runs


def extend(end, d, breps, r):
    """端を、形のいちばん先まで延ばす（端の向き d に、中心線から r 以内にある頂点まで。ねじ部の細い所を拾うため）"""
    far = 0.0
    for b in breps:
        for v in b.Vertices:
            p = v.Location
            if cp.planar_dist(end, p, d) <= r + SAME:
                far = max(far, cp.dot(p - end, d))
    return end + d * far


def tube_vertices(ids, breps):
    """チューブ・管の中心線の頂点 [端, 曲がり点..., 端]。読み取れなければ None"""
    faces = [fc for fc in (face_centers(f) for b in breps for f in b.Faces) if fc]
    if not faces:
        return None
    rmax = max(r for fc in faces for _, r in fc)
    pieces = [[c for c, _ in fc] for fc in faces if max(r for _, r in fc) > rmax - cp.circle_tol()]
    runs = straight_runs(chain(pieces))
    if not runs:
        return None
    text = user_text(ids, "曲げ角度(度)")
    angles = [a for a in text.replace("なし", "").split(",") if a.strip()]
    if text and len(runs) != len(angles) + 1:
        return None
    vs = [runs[0][0]]
    for (a0, a1), (b0, b1) in zip(runs, runs[1:]):
        c = meet(a0, a1 - a0, b0, b1 - b0)
        if c is None:
            return None
        vs.append(c)
    vs.append(runs[-1][1])
    vs[0] = extend(vs[0], cp.unit(vs[0] - vs[1]), breps, rmax)
    vs[-1] = extend(vs[-1], cp.unit(vs[-1] - vs[-2]), breps, rmax)
    return vs


def build(parts, jts=None):
    """骨組みを作る。戻り値の dict：
      "nodes"：[{"pt": Point3d, "kind": "center"|"bend"|"end"|"joint", "parts": set(部品の番号), "port": (中心, 外向き)|None}, ...]
      "edges"：[(点の番号, 点の番号, 部品の番号), ...]
      "failed"：[部品の番号, ...]（読み取れなかった部品）
      "ports"：{部品の番号: [(中心, 外向き), ...]}（継手・バルブの口）
      "linked"：{部品の番号: [(中心, 外向き), ...]}（継手・バルブの口のうち、ほかの部品とつながっている口）
      "centers"：{部品の番号: 点の番号}（継手・バルブの中心）
    本物ではない口（ボールバルブのハンドルの根元や先、ユニオンティーの取付穴など）がある部品は、
    口の数がそのままでは読み取れないとき（口が4つ以上など）と、口が3つ以上のバルブのときに、
    つながった口が2つ以上あって口の数より少なければ、つながった口だけで中心を出し直す。
    口が3つ以上のバルブでつながった口が1つ以下なら、つながった口とねじの口だけで出し直す"""
    if jts is None:
        jts = ln.joints(parts)
    joined = {}
    for i, p, _ in jts:
        joined.setdefault(i, []).append(p)
    raw, parent = [], []

    def add(pt, kind, part, port=None):
        raw.append({"pt": Point3d(pt), "kind": kind, "part": part, "port": port})
        parent.append(len(parent))
        return len(raw) - 1

    def top(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    def join(i, j):
        parent[top(i)] = top(j)

    edges, failed, ports, linked_ports, centers, port_node, tube_ends, flanges = [], [], {}, {}, {}, {}, {}, {}
    for k, (ids, breps) in enumerate(parts):
        if is_tube(ids):
            vs = tube_vertices(ids, breps)
            if vs is None:
                failed.append(k)
                continue
            ns = [add(vs[0], "tip", k)] + [add(v, "bend", k) for v in vs[1:-1]] + [add(vs[-1], "tip", k)]
            edges += [(a, b, k) for a, b in zip(ns, ns[1:])]
            tube_ends[k] = [(ns[0], vs[0], cp.unit(vs[1] - vs[0])), (ns[-1], vs[-1], cp.unit(vs[-2] - vs[-1]))]
            continue
        ps = cp.detect_ports(breps, cp.min_circles_for(ids), ids)
        conn = [p for p in ps if any(q[0].DistanceTo(p[0]) < SAME for q in joined.get(k, []))]
        got = fitting_center(ps) if ps else None
        if (got is None or (is_valve(ids) and len(ps) >= 3)) and 2 <= len(conn) < len(ps):
            ps = conn
            got = fitting_center(ps)
        elif is_valve(ids) and len(ps) >= 3 and len(conn) < 2:
            # 片側だけ（またはどこにも）つながっていないバルブは、つながった口とねじの口だけで中心を出し直す
            real = [p for p in ps if p in conn or cp.thread_of(ids, p)]
            if 2 <= len(real) < len(ps):
                ps = real
                got = fitting_center(ps)
        if got is None:
            failed.append(k)
            continue
        c, kind = got
        ports[k] = ps
        linked_ports[k] = conn
        ns = [add(p[0], "port", k, p) for p in ps]
        for n, node in enumerate(ns):
            port_node[(k, n)] = node
        if is_flange(ids) and len(ps) == 2:
            # 板のフランジはボルト穴が両面に抜けているので、形では面と裏を見分けられない。
            # 中心は、つなぐ相手を寄せ終わってから決める（下）
            flanges[k] = (c, kind, ns, None)
            continue
        if "フランジ" in user_text(ids, "分類") and len(ps) == 2:
            # ねじ込みフランジ（分類「ねじ込み継手 フランジ」）は、ねじの無い口がガスケットの当たる面
            th = [bool(cp.thread_of(ids, p)) for p in ps]
            if th.count(True) == 1:
                flanges[k] = (c, kind, ns, th.index(False))
                continue
        cn = next((node for node, p in zip(ns, ps) if p[0].DistanceTo(c) < SAME), None)
        if cn is None:
            cn = add(c, kind, k)
        else:
            raw[cn]["kind"] = kind
        centers[k] = cn
        edges += [(cn, node, k) for node in ns if node != cn]

    def port_index(k, p):
        return next((n for n, q in enumerate(ports.get(k, [])) if q[0].DistanceTo(p[0]) < SAME), None)

    linked = set()
    for i, p, j in jts:
        n = port_index(i, p)
        if n is not None:
            linked.add((i, n, j))
    claims, mated, inserted = {}, set(), set()
    for i, n, j in linked:
        a = port_node[(i, n)]
        pt, out = ports[i][n]
        if j in tube_ends:
            # チューブ・管の端は、外向きが管の中へ向かう向きと同じで、端が口の面より内側にある口にだけ寄せる。
            # 差し込んだ端が別の口の面に記録されることがある（SOP フランジ）ので、その部品の全部の口を調べる。
            # 遠い側の端まで寄らないよう、端が部品の外形の箱の中にある場合に限る
            box = ln.box_of(parts[i][1], INSIDE)
            for n2, (pt2, out2) in enumerate(ports[i]):
                for e, (node, tip, into) in enumerate(tube_ends[j]):
                    if cp.dot(into, out2) > 0.5 and cp.dot(tip - pt2, out2) <= INSIDE and box.Contains(tip):
                        claims.setdefault((j, e), []).append((tip.DistanceTo(pt2), port_node[(i, n2)], node))
        elif j in ports:
            back = [mm for (jj, mm, ii) in linked if jj == j and ii == i]
            if back:
                mm = min(back, key=lambda x: ports[j][x][0].DistanceTo(pt))
                join(a, port_node[(j, mm)])
                if i in flanges and j in flanges:
                    mated.update((a, port_node[(j, mm)]))
    for got in claims.values():
        _, a, node = min(got, key=lambda g: g[0])
        join(node, a)
        inserted.add(a)
    # フランジの中心はガスケットが当たる面：相手のフランジとつながった口、無ければ管が差し込まれた口の反対側。どちらも無ければ真ん中
    for k, (c, kind, ns, fixed) in flanges.items():
        face = [fixed] if fixed is not None else [m for m in (0, 1) if ns[m] in mated]
        if len(face) != 1:
            face = [1 - m for m in (0, 1) if ns[m] in inserted]
        if len(face) == 1:
            cn = ns[face[0]]
            raw[cn]["kind"] = kind
            edges += [(cn, node, k) for node in ns if node != cn]
        else:
            cn = add(c, kind, k)
            edges += [(cn, node, k) for node in ns]
        centers[k] = cn

    groups = {}
    for i in range(len(raw)):
        groups.setdefault(top(i), []).append(i)
    nodes, index = [], {}
    for root, members in groups.items():
        kinds = [raw[i]["kind"] for i in members]
        if "end" in kinds:
            kind = "end"
        elif "center" in kinds:
            kind = "center"
        elif "bend" in kinds:
            kind = "bend"
        elif len(members) == 1:
            kind = "end"   # どこにもつながっていない口・チューブの端
        else:
            kind = "joint"
        strong = [raw[i]["pt"] for i in members if raw[i]["kind"] in ("end", "center", "bend")]
        fitting = [raw[i]["pt"] for i in members if raw[i]["port"] is not None]
        pts = strong or fitting or [raw[i]["pt"] for i in members]
        pt = Point3d(sum(p.X for p in pts) / len(pts), sum(p.Y for p in pts) / len(pts), sum(p.Z for p in pts) / len(pts))
        index[root] = len(nodes)
        nodes.append({"pt": pt, "kind": kind, "parts": set(raw[i]["part"] for i in members),
                      "port": next((raw[i]["port"] for i in members if raw[i]["port"] is not None), None)})
    out_edges, seen = [], set()
    for a, b, k in edges:
        a, b = index[top(a)], index[top(b)]
        if a == b or nodes[a]["pt"].DistanceTo(nodes[b]["pt"]) < SAME or (a, b, k) in seen:
            continue
        seen.add((a, b, k))
        out_edges.append((a, b, k))
    return {"nodes": nodes, "edges": out_edges, "failed": failed, "ports": ports, "linked": linked_ports,
            "centers": {k: index[top(n)] for k, n in centers.items()}}


def runs(sk, edge_ids):
    """長さを書く区間 [(点, 点, [線の番号, ...]), ...]。継手の中心・曲がり点・行き止まりの間を、つなぎ目を通ってたどる"""
    nodes, edges = sk["nodes"], sk["edges"]
    inc = {}
    for ei in edge_ids:
        a, b, _ = edges[ei]
        inc.setdefault(a, []).append((ei, b))
        inc.setdefault(b, []).append((ei, a))
    out, seen = [], set()
    for n in sorted(inc):
        if nodes[n]["kind"] == "joint":
            continue
        for ei, cur in inc[n]:
            if ei in seen:
                continue
            path = [ei]
            while nodes[cur]["kind"] == "joint":
                nxt = [(e2, o) for e2, o in inc.get(cur, []) if e2 != path[-1]]
                if len(nxt) != 1:
                    break
                path.append(nxt[0][0])
                cur = nxt[0][1]
            seen.update(path)
            if nodes[cur]["kind"] != "joint" and cur != n:
                out.append((n, cur, path))
    return out
