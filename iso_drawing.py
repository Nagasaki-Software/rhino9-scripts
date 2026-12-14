#! python3
# -*- coding: utf-8 -*-
"""モデルから、工場での製作用の寸法入りアイソメ図（管を1本の線で描いた図）を、ライン番号ごとに作る

使い方: 実行するだけ。図面の上側（モデル・スプール図・分解図より上）に、ライン番号ごとの図と部品の表を並べる（レイヤ「アイソメ図」）。
もう一度実行すると、前の図と札を消して描き直す。
線の横の数字は、継手の中心・曲がり点・行き止まりの間の長さ（mm）。フランジはガスケットが当たる面を基準にする。
管とチューブには P1… と番号を振り、切断長さは表に書く。スプールの区切りと番号は spool.py と同じ決め方（部品の情報は書き換えない）。
読み取れない部品には札「アイソメ図：読み取れない」を付ける（レイヤ「アイソメ図の札」。札を消すボタンでも消える）。
ボルト・ナット・ガスケットは描かない。
"""
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import BoundingBox, Point3d, Vector3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import check_mismatch as cm  # noqa: E402  部品の情報の読み方
import check_open_ports as cop  # noqa: E402  分解図のレイヤ
import connect_parts as cp  # noqa: E402  口の太さ
import line_number as ln  # noqa: E402  部品の集め方・ライン番号
import skeleton_graph as sg  # noqa: E402  中心線の骨組み
import spool  # noqa: E402  見る向き・スプールの区切り・現場溶接の札

LAYER = "アイソメ図"
TAG_LAYER = "アイソメ図の札"
FAIL_TAG = "アイソメ図：読み取れない"
NO_LINE = "番号なし"
GRAY = (90, 90, 90)
GAP = 200.0     # 図どうしの間（mm）
ABOVE = 500.0   # モデル・スプール図・分解図のいちばん上から、アイソメ図までの間（mm）
TABLE_HEAD = ["番号", "分類", "型番", "サイズ", "材質", "数量", "切断長さ(mm)", "スプール番号"]


def drawable(parts):
    """図に描く部品（ボルト・ナット・ガスケットを外す）"""
    return [p for p in parts if cm.info(p[0], "分類") not in ln.BOLT_KINDS]


def line_of(parts, k):
    return cm.info(parts[k][0], ln.KEY)


def is_valve(ids):
    return "バルブ" in cm.info(ids, "分類") or "バルブ" in cm.info(ids, "型番")


def has_flange(ids, breps, ps):
    """フランジか（分類に「フランジ」を含むか、口の面にボルト穴がある。メーカーのフランジは分類の書き方が違うため）"""
    return "フランジ" in cm.info(ids, "分類") or any(cp.flange_at_port(breps, p) for p in ps)


def line_parts(parts, name):
    """ラインの部品の番号（読み取れなかった部品・口が1つで線の出ない部品も含む。部品の表用）"""
    return [k for k in range(len(parts)) if (line_of(parts, k) or NO_LINE) == name]


def split_lines(sk, parts):
    """{ライン名: ([自分の線の番号], [つづきの線の番号])}。つづきは、自分の線の点に触れる、ほかのラインの線"""
    own = {}
    for ei, (_, _, k) in enumerate(sk["edges"]):
        own.setdefault(line_of(parts, k) or NO_LINE, []).append(ei)
    out = {}
    for name, eis in own.items():
        mine = set(eis)
        touched = set(n for ei in eis for n in sk["edges"][ei][:2])
        ctx = [ei for ei, (a, b, _) in enumerate(sk["edges"]) if ei not in mine and (a in touched or b in touched)]
        out[name] = (eis, ctx)
    return out


def dims(sk, own, ctx):
    """長さを書く区間 [(長さ mm, 点, 点), ...]。自分の線を1本でも含む区間だけ"""
    mine = set(own)
    return [(sk["nodes"][a]["pt"].DistanceTo(sk["nodes"][b]["pt"]), a, b)
            for a, b, path in sg.runs(sk, own + ctx) if mine.intersection(path)]


def continuations(sk, parts, own, ctx):
    """[(相手のライン名, 相手の側の点), ...]。つづきの線の、自分の線に触れていない側の点"""
    touched = set(n for ei in own for n in sk["edges"][ei][:2])
    out = []
    for ei in ctx:
        a, b, k = sk["edges"][ei]
        item = (line_of(parts, k) or NO_LINE, b if a in touched else a)
        if item not in out:
            out.append(item)
    return out


def symbols(sk, parts, own, ctx):
    """図に描く記号 [(種類, 点の番号, 向き), ...]。
    つなぎ目：フランジどうし "flange"／両側が溶接の部品かフランジ "weld"（現場溶接の札の近くは "field"）／それ以外 "joint"。
    向きは、つなぎ目から出る線の向き（記号をその線に直角にそろえる）。
    部品：バルブ "valve"（口から口への向き。一直線でなければ、中心からつながった口への向き）／
    口の内径が違う一直線の部品で、2つの口のつなぎ方がそろったもの "reducer"（太い側から細い側への向き）。
    ねじ×チューブのストレートのように、ねじの口とねじでない口の組や、フランジには描かない"""
    nodes, edges = sk["nodes"], sk["edges"]
    out = []
    for n in sorted(set(n for ei in own for n in edges[ei][:2])):
        node = nodes[n]
        ks = sorted(node["parts"])
        if len(ks) < 2:
            continue
        a, b, _ = edges[next(ei for ei in own + ctx if n in edges[ei][:2])]
        d = nodes[b if a == n else a]["pt"] - node["pt"]
        if sum(1 for k in ks if "フランジ" in cm.info(parts[k][0], "分類")) >= 2:
            kind = "flange"
        elif all(spool.is_member(parts[k][0]) for k in ks):
            kind = "field" if spool.mark_near(node["pt"]) else "weld"
        else:
            kind = "joint"
        out.append((kind, n, d))
    for k in sorted(set(edges[ei][2] for ei in own)):
        ids, breps = parts[k]
        ps = sk["ports"].get(k)
        if not ps or k not in sk["centers"]:
            continue
        n = sk["centers"][k]
        straight = len(ps) == 2 and cp.dot(cp.unit(ps[0][1]), cp.unit(ps[1][1])) < sg.OPPOSITE
        if is_valve(ids):
            if straight:
                out.append(("valve", n, ps[1][0] - ps[0][0]))
            else:
                legs = sk.get("linked", {}).get(k, []) + ps  # つながった口が先。無ければ口の順（ハンドルの先を指さないため）
                leg = next((p[0] - nodes[n]["pt"] for p in legs if p[0].DistanceTo(nodes[n]["pt"]) > 0.01), None)
                if leg is not None:
                    out.append(("valve", n, leg))
            continue
        if not straight:
            continue
        d0, d1 = cp.section_diameters(breps, ps[0]), cp.section_diameters(breps, ps[1])
        if not (d0 and d1 and abs(d0[0] - d1[0]) > 0.5):
            continue
        if has_flange(ids, breps, ps) or bool(cp.thread_of(ids, ps[0])) != bool(cp.thread_of(ids, ps[1])):
            continue
        big, small = (ps[0], ps[1]) if d0[0] > d1[0] else (ps[1], ps[0])
        out.append(("reducer", n, small[0] - big[0]))
    return out


def spool_names(parts):
    """{部品の番号: スプール番号}（spool.py と同じ区切りと番号。部品の情報は読まない・書かない）"""
    out = {}
    for name, g in spool.find_spools(parts):
        for k in g:
            out[k] = name
    return out


def corner(parts, k):
    bb = ln.box_of(parts[k][1])
    return (round(bb.Min.X, 1), round(bb.Min.Y, 1), round(bb.Min.Z, 1))


def table_rows(parts, ks, spools):
    """部品の表の行（見出しを含む）と、{管・チューブの部品の番号: "P1"}。
    管・チューブは1本ずつ1行（左下手前から P1、P2…）、それ以外は分類・型番・サイズ・材質が同じものをまとめて個数を書く（材質が違う物を1行にしないため、設計書より材質を1つ足した）"""
    tubes = sorted((k for k in ks if sg.is_tube(parts[k][0])), key=lambda k: corner(parts, k))
    names = {k: "P{}".format(n + 1) for n, k in enumerate(tubes)}
    rows = [list(TABLE_HEAD)]
    for k in tubes:
        ids = parts[k][0]
        rows.append([names[k], cm.info(ids, "分類"), cm.info(ids, "型番"), cm.info(ids, "サイズ"), cm.info(ids, "材質"),
                     "1", cm.info(ids, "切断長さ(mm)"), spools.get(k, "")])
    groups = {}
    for k in ks:
        if k not in names:
            ids = parts[k][0]
            key = (cm.info(ids, "分類"), cm.info(ids, "型番"), cm.info(ids, "サイズ"), cm.info(ids, "材質"))
            groups.setdefault(key, []).append(k)
    for key in sorted(groups):
        g = groups[key]
        rows.append([""] + list(key) + [str(len(g)), "", "・".join(sorted(set(spools[k] for k in g if k in spools)))])
    return rows, names


def view_axes():
    """図の上の右向き R と上向き U（spool.VIEW_DIR から見た向き。スプール図の線画と同じ見え方）"""
    d = Vector3d(*spool.VIEW_DIR)
    d.Unitize()
    r = Vector3d.CrossProduct(-d, Vector3d.ZAxis)
    r.Unitize()
    u = Vector3d.CrossProduct(r, -d)
    u.Unitize()
    return r, u


R_AX, U_AX = view_axes()


def project(p):
    """アイソメ図の平面へ写す（見る向きに直角な長さは、そのまま mm）"""
    v = Vector3d(p)
    return Point3d(cp.dot(v, R_AX), cp.dot(v, U_AX), 0.0)


def flat_dir(v):
    """3次元の向きを、図の上の向き（長さ1）にする。見る向きと平行で長さが無ければ None"""
    w = Vector3d(cp.dot(v, R_AX), cp.dot(v, U_AX), 0.0)
    if w.Length < 1e-9:
        return None
    w.Unitize()
    return w


def angle_of(w):
    """文字が逆さにならない向き（度）"""
    a = math.degrees(math.atan2(w.Y, w.X)) if w is not None else 0.0
    if a > 90.0:
        a -= 180.0
    elif a <= -90.0:
        a += 180.0
    return a


def new_text(text, h):
    """文字を、ワールドの XY 面（今の作業平面に関係なく）に、枠の高さがちょうど h になるように、原点に作る"""
    o = Point3d(0, 0, 0)
    oid = rs.AddText(text, Rhino.Geometry.Plane(o, Vector3d.ZAxis), h)
    bb = rs.BoundingBox(oid)
    tall = bb[3].Y - bb[0].Y if bb else 0.0
    if tall > 1e-6:
        rs.TransformObject(oid, Rhino.Geometry.Transform.Scale(o, h / tall))  # 作業平面に左右されない一様な倍率
    return oid


def place(oid, left, y, top=False):
    """文字の枠の左端を left に、下端（top=True なら上端）を y に動かす（文字のそろえの設定に左右されない）"""
    bb = rs.BoundingBox(oid)
    rs.MoveObject(oid, Vector3d(left - bb[0].X, y - (bb[2].Y if top else bb[0].Y), 0))
    return oid


def text_at(text, pt, h, angle=0.0, lift=0.0):
    """文字を、下の辺の真ん中が pt の lift 上に来るように、向き angle（度）で置く"""
    oid = new_text(text, h)
    bb = rs.BoundingBox(oid)
    rs.MoveObject(oid, Vector3d(-(bb[0].X + bb[1].X) / 2.0, -bb[0].Y + lift, 0))
    if angle:
        rs.RotateObject(oid, Point3d(0, 0, 0), angle, Vector3d.ZAxis)
    rs.MoveObject(oid, Vector3d(pt))
    return oid


def side(w):
    return Vector3d(-w.Y, w.X, 0)


def solid_pattern():
    """塗りつぶしのハッチの番号（名前は言語で違う（「塗りつぶし」など）ので、塗り方の種類で探す。無ければ足す）"""
    for p in sc.doc.HatchPatterns:
        if not p.IsDeleted and p.FillType == Rhino.DocObjects.HatchPatternFillType.Solid:
            return p.Index
    return sc.doc.HatchPatterns.Add(Rhino.DocObjects.HatchPattern.Defaults.Solid)


def weld_dot(c, h):
    """溶接の黒丸（円と、その中の塗りつぶし）"""
    circle = rs.AddCircle(Rhino.Geometry.Plane(c, Vector3d.ZAxis), h * 0.3)
    made = Rhino.Geometry.Hatch.Create(rs.coercecurve(circle), solid_pattern(), 0.0, 1.0, sc.doc.ModelAbsoluteTolerance)
    if not made:
        raise Exception("溶接の黒丸（塗りつぶし）を作れませんでした。")
    return [circle] + [sc.doc.Objects.AddHatch(x) for x in made]


def ticks(c, w, h, count):
    """線の向き w に直角な短い線（1本：ねじ込み・チューブ継手、2本：フランジの面）"""
    n = side(w)
    offs = [0.0] if count == 1 else [-h * 0.2, h * 0.2]
    return [rs.AddLine(c + w * o - n * h * 0.5, c + w * o + n * h * 0.5) for o in offs]


def bowtie(c, w, h):
    """バルブ：三角を2つ向かい合わせた形"""
    n, s = side(w), h * 0.6
    out = []
    for e in (c - w * s, c + w * s):
        out.append(rs.AddPolyline([e + n * s * 0.6, c, e - n * s * 0.6, e + n * s * 0.6]))
    return out


def trapezoid(c, w, h):
    """レデューサ：台形（w は太い側から細い側への向き）"""
    n, s = side(w), h * 0.6
    a, b = c - w * s, c + w * s
    return [rs.AddPolyline([a + n * s * 0.7, b + n * s * 0.35, b - n * s * 0.35, a - n * s * 0.7, a + n * s * 0.7])]


def axes_mark(o, h):
    """X・Y・Z の向きの矢印"""
    ids = []
    for name, v in (("X", Vector3d.XAxis), ("Y", Vector3d.YAxis), ("Z", Vector3d.ZAxis)):
        w = flat_dir(v)
        e = o + w * h * 3.0
        n = side(w)
        ids += [rs.AddLine(o, e), rs.AddLine(e, e - w * h * 0.6 + n * h * 0.3), rs.AddLine(e, e - w * h * 0.6 - n * h * 0.3),
                text_at(name, e + w * h * 0.5, h * 0.8)]
    return ids


def draw_table(rows, left, top, h):
    """表を、列ごとに幅をそろえて描く（各マスは枠の左上を合わせて置く。見出しと2行目の真ん中に線）"""
    ids, x = [], left
    for c in range(len(rows[0])):
        col = [place(new_text(row[c], h), x, top - r * h * 1.8, True) for r, row in enumerate(rows) if row[c]]
        width = max([rs.BoundingBox(i)[1].X - rs.BoundingBox(i)[0].X for i in col] or [h])
        ids += col
        x += width + h * 1.5
    y = top - h * 1.4
    ids.append(rs.AddLine(Point3d(left, y, 0), Point3d(x - h * 1.5, y, 0)))
    return ids


def spool_marks(sk, own, spools, flat, h):
    """スプール番号を、そのスプールの線のまわりに枠で囲って書く"""
    by = {}
    for ei in own:
        k = sk["edges"][ei][2]
        if k in spools:
            by.setdefault(spools[k], []).extend(sk["edges"][ei][:2])
    ids = []
    for name in sorted(by):
        pts = [flat[n] for n in by[name]]
        c = Point3d(sum(p.X for p in pts) / len(pts), sum(p.Y for p in pts) / len(pts), 0)
        t = text_at(name, c + Vector3d(h * 5.0, h * 3.0, 0), h * 0.8)
        bb, mg = rs.BoundingBox(t), h * 0.25
        x0, x1, y0, y1 = bb[0].X - mg, bb[1].X + mg, bb[0].Y - mg, bb[2].Y + mg
        ids += [t, rs.AddPolyline([Point3d(x0, y0, 0), Point3d(x1, y0, 0), Point3d(x1, y1, 0), Point3d(x0, y1, 0),
                                   Point3d(x0, y0, 0)])]
    return ids


def draw_block(sk, parts, name, own, ctx, spools):
    """1つのラインの図と表を、写した座標のまま描く。戻り値は作った物の ID の一覧"""
    nodes, edges = sk["nodes"], sk["edges"]
    flat = {n: project(nodes[n]["pt"]) for ei in own + ctx for n in edges[ei][:2]}
    bb = BoundingBox.Empty
    for p in flat.values():
        bb.Union(p)
    h = max(10.0, bb.Diagonal.Length * 0.03)
    mine = set(own)
    ids = []
    for ei in own + ctx:
        a, b, _ = edges[ei]
        if flat[a].DistanceTo(flat[b]) < 1e-6:
            continue  # 見る向きと平行な線は点になるので描かない
        oid = rs.AddLine(flat[a], flat[b])
        if ei not in mine:
            rs.ObjectColor(oid, GRAY)
        ids.append(oid)
    for length, a, b in dims(sk, own, ctx):
        w = flat_dir(nodes[b]["pt"] - nodes[a]["pt"])
        if w is not None:
            ids.append(text_at("{:.0f}".format(length), (flat[a] + flat[b]) / 2.0, h, angle_of(w), h * 0.4))
    for other, n in continuations(sk, parts, own, ctx):
        t = text_at("つづき：" + other, flat[n] + Vector3d(0, h * 0.6, 0), h * 0.8)
        rs.ObjectColor(t, GRAY)
        ids.append(t)
    for kind, n, d in symbols(sk, parts, own, ctx):
        w = flat_dir(d)
        if w is None:
            continue
        c = flat[n]
        if kind in ("weld", "field"):
            ids += weld_dot(c, h)
            if kind == "field":
                ids.append(text_at("現場", c + Vector3d(0, h * 0.7, 0), h * 0.8))
        elif kind == "flange":
            ids += ticks(c, w, h, 2)
        elif kind == "joint":
            ids += ticks(c, w, h, 1)
        elif kind == "valve":
            ids += bowtie(c, w, h)
        elif kind == "reducer":
            ids += trapezoid(c, w, h)
    rows, names = table_rows(parts, line_parts(parts, name), spools)
    for k, label in names.items():
        segs = [edges[ei] for ei in own if edges[ei][2] == k and flat[edges[ei][0]].DistanceTo(flat[edges[ei][1]]) > 1e-6]
        if segs:
            a, b, _ = max(segs, key=lambda e: flat[e[0]].DistanceTo(flat[e[1]]))
            w = flat_dir(nodes[b]["pt"] - nodes[a]["pt"])
            ids.append(text_at(label, (flat[a] + flat[b]) / 2.0, h * 0.8, angle_of(w), -h * 1.3))
    ids += spool_marks(sk, own, spools, flat, h)
    ids += axes_mark(Point3d(bb.Min.X - h * 5.0, bb.Min.Y, 0), h)
    ids = [i for i in ids if i]
    box = rs.BoundingBox(ids)  # ここまでに描いた物の範囲（見出しと表は、この外に置く）
    ids.append(place(new_text(name, h * 1.5), box[0].X, box[2].Y + h))
    ids += draw_table(rows, box[0].X, box[0].Y - h * 2.0, h)
    return ids


def top_of_others(model):
    """部品（model の範囲）・スプール図・分解図を合わせた範囲"""
    bb = BoundingBox(model.Min, model.Max)
    for oid in rs.AllObjects() or []:
        layer = rs.ObjectLayer(oid)
        if layer == spool.LAYER or cop.is_explode_layer(layer):
            box = rs.BoundingBox(oid)
            if box:
                for p in box:
                    bb.Union(p)
    return bb


def clear():
    """前のアイソメ図と札を消す（レイヤの中だけ。レイヤは残す）"""
    for name, color in ((LAYER, (0, 0, 0)), (TAG_LAYER, (255, 128, 0))):
        if not rs.IsLayer(name):
            rs.AddLayer(name, color=color)
            continue
        rs.LayerVisible(name, True)
        rs.LayerLocked(name, False)
        old = rs.ObjectsByLayer(name) or []
        if old:
            rs.ShowObjects(old)
            rs.UnlockObjects(old)
            rs.DeleteObjects(old)


def iso_drawing():
    print("つながりを調べています...")
    every = ln.parts_in_doc()
    parts = drawable(every)
    if not parts:
        print("部品がありません。")
        return
    rs.EnableRedraw(False)
    try:
        clear()
        sk = sg.build(parts)
        spools = spool_names(parts)
        lines = split_lines(sk, parts)
        model = ln.box_of([b for _, breps in every for b in breps])
        x, y = model.Min.X, top_of_others(model).Max.Y + ABOVE  # 左端はモデルの左端にそろえる
        for name in sorted(lines, key=lambda n: (n == NO_LINE, n)):
            own, ctx = lines[name]
            ids = draw_block(sk, parts, name, own, ctx, spools)
            box = rs.BoundingBox(ids)
            rs.MoveObjects(ids, Vector3d(x - box[0].X, y - box[0].Y, 0))
            for i in ids:
                rs.ObjectLayer(i, LAYER)
            x += (box[1].X - box[0].X) + GAP
        for k in sk["failed"]:
            rs.ObjectLayer(rs.AddTextDot(FAIL_TAG, ln.box_of(parts[k][1]).Center), TAG_LAYER)
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    lost = sorted(set(line_of(parts, k) or NO_LINE for k in sk["failed"]) - set(lines))
    for name in lost:
        print("{} は読み取れた部品が無いので、図を作りませんでした。".format(name))
    msg = "完了: アイソメ図を {} 枚作りました（レイヤ「{}」）。".format(len(lines), LAYER)
    if sk["failed"]:
        msg += "読み取れない部品が {} 個あります（札「{}」）。".format(len(sk["failed"]), FAIL_TAG)
    print(msg)


if __name__ == "__main__":
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("アイソメ図", iso_drawing)
