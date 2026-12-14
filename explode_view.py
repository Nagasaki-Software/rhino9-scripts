#! python3
# -*- coding: utf-8 -*-
"""選んだ部品を、つながっている口の向きに沿って引き離した「分解図」を作る。
元の部品は動かさず、写しを図面の手前（-Y 側）に作る。写しの右には、斜め上から見た線画を作る。
分解図は名前を付けていくつでも作れる。レイヤ「分解図::名前::立体」「分解図::名前::線画」に置く。
写しは、部品表・つなぎ忘れ・ぶつかり・食い違い・ライン番号・スプール図・3D PDF（図面全体）には数えない。
"""
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
import System
from Rhino.Geometry import BoundingBox, Point3d, Vector3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口・グループ・Brep の読み方を共用する
import check_open_ports as cop  # noqa: E402  分解図のレイヤの判定を共用する
import line_number as ln  # noqa: E402  つながりの見つけ方・ボルトの組の判定を共用する
import explode_logic as el  # noqa: E402
import spool  # noqa: E402  隠れる線を消したアイソメの線画・文字の置き方を共用する

ROOT = cop.EXPLODE
SOLID, DRAW = "立体", "線画"
MARGIN = 500.0           # 元の配管・前の分解図との間（mm）
DRAW_GAP = 200.0         # 立体と線画の間（mm）
KEY_CENTER = "分解図_中心"              # 写しを作ったときの中心（手で動かした量を知るため）
KEY_ENDS = ("分解図_端A", "分解図_端B")  # 点線の両端の写しの ID
KEY_PTS = ("分解図_点A", "分解図_点B")   # 点線を作ったときの両端の点
DASHED = ("破線", "Dashed")   # 点線の線種の名前（日本語の Rhino の既定・英語の名前）
TEXT_RATE, TEXT_MIN = 0.015, 5.0   # 線画の字の高さ：線画の対角の 1.5 %、いちばん小さくて 5 mm


def layer_of(name, sub=None):
    return ROOT + "::" + name + ("::" + sub if sub else "")


def view_names():
    if not rs.IsLayer(ROOT):
        return []
    return sorted(ch.split("::")[-1] for ch in rs.LayerChildren(ROOT) or [])


def ensure_layers(name):
    """分解図のレイヤを作り、表示して鍵を外す（隠した・鍵のかかったレイヤの物は消せないため）"""
    if not rs.IsLayer(ROOT):
        rs.AddLayer(ROOT)
    for full, short, parent in ((layer_of(name), name, ROOT),
                                (layer_of(name, SOLID), SOLID, layer_of(name)),
                                (layer_of(name, DRAW), DRAW, layer_of(name))):
        if not rs.IsLayer(full):
            rs.AddLayer(short, parent=parent)
    for layer in (ROOT, layer_of(name), layer_of(name, SOLID), layer_of(name, DRAW)):
        rs.LayerVisible(layer, True)
        rs.LayerLocked(layer, False)


def objects_on(layer):
    return list(rs.ObjectsByLayer(layer) or []) if rs.IsLayer(layer) else []


def clear(layer):
    """layer の物を消す。隠した物・鍵のかかった物も消す"""
    for i in objects_on(layer):
        obj = sc.doc.Objects.FindId(i)
        if obj:
            sc.doc.Objects.Delete(obj, True, True)


def is_free(oid):
    """分解図・札・印のレイヤに無い物か"""
    name = rs.ObjectLayer(oid)
    return not cop.is_explode_layer(name) and name not in ln.NOT_PARTS


def is_copyable(oid):
    """写しにする物か：立体の種類で、隠れておらず鍵もかかっていない（同じグループの札などは写さない）"""
    obj = sc.doc.Objects.FindId(oid)
    return (obj is not None and is_free(oid) and bool(rs.ObjectType(oid) & PICK_TYPES)
            and obj.IsSelectable(True, False, False, False))


def parts_of(ids):
    """選んだ物を部品にまとめる：[(ID 一覧, Brep 一覧), ...]。グループは 1 つの部品"""
    seen, parts = set(), []
    for oid in ids or []:
        if str(oid) in seen or not is_free(oid):
            continue
        members = [i for i in cp.part_ids(oid) if is_copyable(i)]
        seen.update(str(i) for i in members)
        breps = cp.breps_of(members)
        if breps:
            parts.append((members, breps))
    return parts


def label(ids, key):
    for i in ids:
        v = rs.GetUserText(i, key)
        if v:
            return v
    return ""


def name_of(ids):
    return el.part_name(label(ids, "分類"), label(ids, "型番"), label(ids, "サイズ"))


def kind_of(oid):
    return rs.GetUserText(oid, "分類") or ""


def tup(v):
    return (v.X, v.Y, v.Z)


def box_ids(ids):
    return ln.box_of(cp.breps_of(ids))


def fmt(p):
    return "{:.6f},{:.6f},{:.6f}".format(p.X, p.Y, p.Z)


def parse(text):
    return Point3d(*[float(x) for x in text.split(",")])


def make_edges(parts, skip):
    """つながり [(a, b, 点, 向き, 間隔), ...]。向きは a から b へ離れる向き。間隔は 2 つの口の外径の大きいほう。
    skip の部品（ボルトの組）は入れない"""
    recs = {}
    for i, port, j in ln.joints(parts):
        if i in skip or j in skip:
            continue
        key = (min(i, j), max(i, j))
        sec = cp.section_diameters(parts[i][1], port)
        gap = sec[1] if sec else 0.0
        if key in recs:
            recs[key][4] = max(recs[key][4], gap)
            continue
        c, n = port
        recs[key] = [key[0], key[1], tup(c), tup(n) if i == key[0] else tup(n * -1.0), gap]
    return [tuple(r) for r in recs.values()]


CONTACT = 3.0   # ガスケット・ボルトの縁の点が、部品からこれ以内なら触れているとみなす（mm。ボルト穴のすき間を含む）


def edge_points(breps, n=12):
    pts = []
    for b in breps:
        for e in b.Edges:
            pts += [e.PointAt(t) for t in e.DivideByCount(n, True) or []]
    return pts


def contacts(points, breps):
    return sum(1 for p in points if any(b.ClosestPoint(p).DistanceTo(p) <= CONTACT for b in breps))


def bolt_sets(parts):
    """ボルトの組ごとに、挟んでいる部品（多くても 2 つ）。ガスケット（無ければボルト・ナット）の縁の点が
    いちばん多く触れている部品を選ぶ。斜めの配管では、箱が重なるだけの管・バルブも近くに来るため"""
    others = [k for k, (ids, _) in enumerate(parts) if not ln.is_bolt_set(ids)]
    boxes = {k: ln.box_of(parts[k][1]) for k in others}
    out = {}
    for k, (ids, breps) in enumerate(parts):
        if not ln.is_bolt_set(ids):
            continue
        gk = [i for i in ids if kind_of(i) == "ガスケット"]
        src = cp.breps_of(gk) if gk else breps
        bb = ln.box_of(src)
        bb.Inflate(CONTACT)
        pts = edge_points(src)
        scored = sorted((-contacts(pts, parts[o][1]), o) for o in others if ln.touches(bb, boxes[o]))
        out[k] = [o for c, o in scored if c < 0][:2]
    return out


def axis_between(parts, fa, fb):
    ca, cb = ln.box_of(parts[fa][1]).Center, ln.box_of(parts[fb][1]).Center
    u = cb - ca
    u.Unitize()
    return ca, cb, u


def bolt_offsets(parts, k, fa, fb, offs, gap):
    """ばらした組の 1 個ずつの動かす量 {ID 文字列: (x, y, z)} と、点線にする (ボルト, ナット) の組"""
    ca, cb, u = axis_between(parts, fa, fb)
    mid = Point3d((ca.X + cb.X) / 2.0, (ca.Y + cb.Y) / 2.0, (ca.Z + cb.Z) / 2.0)
    geo = [i for i in parts[k][0] if rs.ObjectType(i) in ln.GEO_TYPES]
    centers = {str(i): box_ids([i]).Center for i in geo}
    nut_side = {str(i): ("a" if cp.dot(centers[str(i)] - mid, u) < 0 else "b")
                for i in geo if kind_of(i) == "六角ナット"}
    sides = list(nut_side.values())
    head = "b" if sides and sides.count("a") >= sides.count("b") else "a"
    out = {}
    for i in geo:
        kind = kind_of(i)
        length, side = 0.0, nut_side.get(str(i), head)
        if kind == "六角ボルト":
            ts = [cp.dot(p - ca, u) for p in box_ids([i]).GetCorners()]
            length = max(ts) - min(ts)
        out[str(i)] = el.bolt_piece_offset(kind, offs[fa], offs[fb], tup(u), side, length, gap)
    pairs = []
    nuts = [i for i in geo if kind_of(i) == "六角ナット"]
    for b in (i for i in geo if kind_of(i) == "六角ボルト"):
        if not nuts:
            break
        cb_ = centers[str(b)]

        def off_axis(n):
            v = centers[str(n)] - cb_
            return (v - u * cp.dot(v, u)).Length
        pairs.append((b, min(nuts, key=off_axis)))
    return out, pairs


def explode(parts):
    """動かす量 {ID 文字列: (x, y, z)}、点線 [(ID a, 点 a, ID b, 点 b)]（動かす前の座標）、基準の名前、
    たどり着けなかった部品の名前、ばらした組の番号の集まり"""
    sets = bolt_sets(parts)
    split = {k: hit for k, hit in sets.items() if len(hit) == 2}
    edges = make_edges(parts, set(sets))
    have = set((a, b) for a, b, _, _, _ in edges)
    for fa, fb in split.values():
        key = (min(fa, fb), max(fa, fb))
        if key not in have:
            ca, cb, u = axis_between(parts, key[0], key[1])
            mid = ((ca.X + cb.X) / 2.0, (ca.Y + cb.Y) / 2.0, (ca.Z + cb.Z) / 2.0)
            edges.append((key[0], key[1], mid, tup(u), 0.0))
            have.add(key)
    sizes = [ln.box_of(b).Diagonal.Length for _, b in parts]
    base, offs, used = el.plan_offsets(len(parts), edges, sizes)
    zero = (0.0, 0.0, 0.0)
    moves, lines = {}, []
    for k, (ids, _) in enumerate(parts):
        if k not in sets:
            for i in ids:
                moves[str(i)] = offs[k] or zero
    for e in used:
        a, b, p, _, _ = edges[e]
        lines.append((parts[a][0][0], p, parts[b][0][0], p))
    gaps = dict(((a, b), g) for a, b, _, _, g in edges)
    for k, hit in sets.items():
        ids = parts[k][0]
        if k in split and offs[hit[0]] is not None:
            fa, fb = hit
            pieces, pairs = bolt_offsets(parts, k, fa, fb, offs, gaps.get((min(fa, fb), max(fa, fb)), 0.0))
            for i in ids:
                moves[str(i)] = pieces.get(str(i), offs[fa])
            for b, n in pairs:
                lines.append((b, tup(box_ids([b]).Center), n, tup(box_ids([n]).Center)))
        else:
            follow = next((h for h in hit if offs[h] is not None), None)
            for i in ids:
                moves[str(i)] = offs[follow] if follow is not None else zero
    unreached = [name_of(parts[k][0]) for k in range(len(parts)) if offs[k] is None and k not in sets]
    base_name = name_of(parts[base][0]) if base is not None else ""
    return moves, lines, base_name, unreached, set(split)


def boxes():
    """(元の図面の箱, 分解図の物すべての箱)。隠した物も入れる"""
    st = Rhino.DocObjects.ObjectEnumeratorSettings()
    st.HiddenObjects, st.LockedObjects = True, True
    st.IncludeLights, st.IncludeGrips = False, False
    model, views = BoundingBox.Empty, BoundingBox.Empty
    for o in sc.doc.Objects.GetObjectList(st):
        bb = o.Geometry.GetBoundingBox(True)
        if not bb.IsValid:
            continue
        if cop.is_explode_layer(sc.doc.Layers[o.Attributes.LayerIndex].FullPath):
            views.Union(bb)
        else:
            model.Union(bb)
    return model, views


def view_box(name):
    bb = BoundingBox.Empty
    for layer in (layer_of(name), layer_of(name, SOLID), layer_of(name, DRAW)):
        for i in objects_on(layer):
            bb.Union(sc.doc.Objects.FindId(i).Geometry.GetBoundingBox(True))
    return bb


def place(moves, keep=None):
    """写しを置く場所への平行移動。keep = (左端 x, 奥の端 y)。無ければ元の配管・前の分解図の手前"""
    bb = BoundingBox.Empty
    for sid, v in moves.items():
        b = sc.doc.Objects.FindId(System.Guid(sid)).Geometry.GetBoundingBox(True)
        if b.IsValid:
            bb.Union(BoundingBox(b.Min + Vector3d(*v), b.Max + Vector3d(*v)))
    if keep is None:
        model, views = boxes()
        top = min(model.Min.Y, views.Min.Y) if views.IsValid else model.Min.Y
        keep = (model.Min.X, top - MARGIN)
    return Vector3d(keep[0] - bb.Min.X, keep[1] - bb.Max.Y, 0.0)


def dashed_name():
    """図面にある点線の線種の名前。無ければ Rhino の既定の線種を読み込む（新しい図面には線種が無いことがある）"""
    for _ in range(2):
        names = rs.LinetypeNames() or []
        for n in DASHED:
            if n in names:
                return n
        sc.doc.Linetypes.LoadDefaultLinetypes()
    return None


def set_dashed(oid):
    name = dashed_name()
    if name:
        rs.ObjectLinetype(oid, name)


def add_centerline(a, pa, b, pb, layer):
    oid = rs.AddLine(pa, pb)
    rs.ObjectLayer(oid, layer)
    set_dashed(oid)
    for key, v in zip(KEY_ENDS, (a, b)):
        rs.SetUserText(oid, key, str(v))
    for key, p in zip(KEY_PTS, (pa, pb)):
        rs.SetUserText(oid, key, fmt(p))
    return oid


def copy_with(moves, shift, layer):
    """写しを作り、元のグループから外して layer に置く。{元の ID 文字列: 写しの ID}"""
    index = sc.doc.Layers.FindByFullPath(layer, -1)
    out = {}
    for sid, v in moves.items():
        new = rs.CopyObject(sid, Vector3d(*v) + shift)
        if not new:
            continue
        attr = sc.doc.Objects.FindId(new).Attributes.Duplicate()
        attr.RemoveFromAllGroups()
        attr.LayerIndex = index
        sc.doc.Objects.ModifyAttributes(new, attr, True)
        rs.SetUserText(new, KEY_CENTER, fmt(box_ids([new]).Center))
        out[sid] = new
    return out


def solid_ids(name):
    return [i for i in objects_on(layer_of(name, SOLID)) if rs.ObjectType(i) in ln.GEO_TYPES]


def centerline_ids(name):
    return [i for i in objects_on(layer_of(name, SOLID)) if rs.GetUserText(i, KEY_ENDS[0])]


def refresh_centerlines(name):
    """写しの今の位置に合わせて点線の端を動かす（作ったときの中心からずれた分だけ）。端の写しが無い点線は消す"""
    left = 0
    for oid in centerline_ids(name):
        ends = []
        for kid, kpt in zip(KEY_ENDS, KEY_PTS):
            part = rs.GetUserText(oid, kid)
            if not part or not rs.IsObject(part):
                ends = None
                break
            p = el.shifted(tup(parse(rs.GetUserText(oid, kpt))), tup(parse(rs.GetUserText(part, KEY_CENTER))),
                           tup(box_ids([part]).Center))
            ends.append(Point3d(*p))
        if ends is None:
            rs.DeleteObject(oid)
            continue
        sc.doc.Objects.Replace(oid, Rhino.Geometry.LineCurve(ends[0], ends[1]))
        left += 1
    return left


def group_parts(ids):
    """写しを部品にまとめる（グループは 1 つ）"""
    keep = set(str(i) for i in ids)
    seen, parts = set(), []
    for oid in ids:
        if str(oid) in seen:
            continue
        members = [i for i in cp.part_ids(oid) if str(i) in keep]
        seen.update(str(i) for i in members)
        breps = cp.breps_of(members)
        if breps:
            parts.append((members, breps))
    return parts


def nearest(curves, p):
    best = None
    for c in curves:
        ok, t = c.ClosestPoint(p)
        if ok:
            q = c.PointAt(t)
            if best is None or q.DistanceTo(p) < best.DistanceTo(p):
                best = q
    return best or p


def text_width(text, h):
    te = Rhino.Geometry.TextEntity.Create(text, Rhino.Geometry.Plane.WorldXY, sc.doc.DimStyles.Current, False, 0, 0)
    te.TextHeight = h
    bb = te.GetBoundingBox(True)
    return bb.Max.X - bb.Min.X


def add_leader(text, a, b, h):
    """a から b への引出線。文字は b の右に付く（b が a より右のとき）"""
    pts = System.Array[Point3d]([a, b])
    ld = Rhino.Geometry.Leader.Create(text, Rhino.Geometry.Plane.WorldXY, sc.doc.DimStyles.Current, pts)
    ld.TextHeight = h
    return sc.doc.Objects.AddLeader(ld)


def draw_lines(name):
    """立体の右に、線画・点線・名前・引出線を作り直す。戻り値は線画の線の数（作れなければ 0）"""
    layer = layer_of(name, DRAW)
    clear(layer)
    parts = group_parts(solid_ids(name))
    breps = [b for _, bs in parts for b in bs]
    if not breps:
        return 0
    crvs, flat = spool.iso_curves(breps, spool.iso_viewport())
    if not crvs:
        return 0
    bb = BoundingBox.Empty
    for c in crvs:
        bb.Union(c.GetBoundingBox(True))
    solid = ln.box_of(breps)
    h = max(TEXT_MIN, bb.Diagonal.Length * TEXT_RATE)
    # 上から順に：分解図の名前（上端を立体の上端にそろえる。次の分解図の置き場所を立体の上端からずらさないため）
    # → 上の列の部品名 → 線画 → 下の列の部品名
    left, top = solid.Max.X + DRAW_GAP, solid.Max.Y
    move = Rhino.Geometry.Transform.Translation(left - bb.Min.X, top - h * 6.0 - bb.Max.Y, 0.0)
    ids, drawn = [], []
    for c in crvs:
        c.Transform(move)
        drawn.append(c)
        ids.append(sc.doc.Objects.AddCurve(c))
    ids.append(spool.add_text(name, Point3d(left, top - h * 1.5, 0), h * 1.5))
    for oid in centerline_ids(name):
        crv = rs.coercecurve(oid)
        lid = rs.AddLine(move * (flat * crv.PointAtStart), move * (flat * crv.PointAtEnd))
        set_dashed(lid)
        ids.append(lid)
    out = BoundingBox.Empty
    for c in drawn:
        out.Union(c.GetBoundingBox(True))
    # 部品名は、線画の上半分の部品なら上の列、下半分なら下の列に、左から部品の位置の順に並べる。
    # 名前の書き出しは部品の少し右（引出線が名前の文字の下をくぐらないように）。重なるものは右へずらす
    land = sc.doc.DimStyles.Current.LeaderLandingLength
    rows = {True: [], False: []}
    for text, members in el.label_groups([name_of(pids) for pids, _ in parts]):
        anchor = nearest(drawn, move * (flat * ln.box_of(parts[members[0]][1]).Center))
        rows[anchor.Y >= out.Center.Y].append((text, anchor, text_width(text, h) + land))
    for up, items in rows.items():
        y = top - h * 3.5 if up else out.Min.Y - h * 2.0
        lefts = el.row_lefts([(a.X + h, w) for _, a, w in items], h)
        for (text, anchor, _), x in zip(items, lefts):
            ids.append(add_leader(text, anchor, Point3d(x, y, 0.0), h))
    for i in ids:
        rs.ObjectLayer(i, layer)
    return len(crvs)


def redraw(name):
    """手で動かした写しに合わせて点線を引き直し、線画を作り直す"""
    ensure_layers(name)
    refresh_centerlines(name)
    return draw_lines(name)


def make_view(name, parts, keep=None):
    """分解図（立体と点線）を作る"""
    ensure_layers(name)
    moves, lines, base, unreached, split = explode(parts)
    shift = place(moves, keep)
    layer = layer_of(name, SOLID)
    copies = copy_with(moves, shift, layer)
    for k, (ids, _) in enumerate(parts):
        if k not in split and len(ids) > 1:
            g = rs.AddGroup()
            rs.AddObjectsToGroup([copies[str(i)] for i in ids if str(i) in copies], g)
    for a, pa, b, pb in lines:
        A = Point3d(*pa) + Vector3d(*moves[str(a)]) + shift
        B = Point3d(*pb) + Vector3d(*moves[str(b)]) + shift
        add_centerline(copies[str(a)], A, copies[str(b)], B, layer)
    n = draw_lines(name)
    return {"部品": len(parts), "基準": base, "つながっていない": unreached, "写し": copies, "点線": len(lines),
            "線画": n}


def rebuild(name, parts):
    """分解図 name を、選び直した部品で作り直す。立体の左奥の角の場所は前と同じにする"""
    old = box_ids(solid_ids(name))   # 引出線は立体の外へはみ出すので、立体だけの箱で場所を覚える
    keep = (old.Min.X, old.Max.Y) if old.IsValid else None
    ensure_layers(name)
    for sub in (None, SOLID, DRAW):
        clear(layer_of(name, sub))
    return make_view(name, parts, keep)


PICK_TYPES = 8 | 16 | 32 | 4096 | 262144 | 1073741824   # 面・ポリサーフェス・メッシュ・ブロック・SubD・押し出し


def pick_parts():
    ids = rs.GetObjects("分解図にする部品を選んでください（Enter で決定）", PICK_TYPES, preselect=True,
                        custom_filter=lambda obj, geo, ci: is_free(obj.Id))
    return parts_of(ids) if ids else []


def ask(message, items):
    return Rhino.UI.Dialogs.ShowListBox("分解図", message, items, items[0])


def ask_name(names):
    default = el.next_name(names)
    while True:
        s = rs.StringBox("分解図の名前を入れてください", default, "分解図")
        if s is None:
            return None
        s = s.strip()
        if s in names:
            rs.MessageBox("「{}」はもうあります。別の名前にしてください。".format(s), 0, "分解図")
        elif not s or "::" in s or not Rhino.DocObjects.Layer.IsValidName(s):
            rs.MessageBox("その名前はレイヤの名前に使えません。別の名前にしてください。", 0, "分解図")
        else:
            return s


def report(name, r):
    msg = "{}：部品 {} 個を引き離し、".format(name, r["部品"])
    msg += "線画を作りました。" if r.get("線画") else "線画は作れませんでした。"
    if r["つながっていない"]:
        msg += "\n\nどれともつながっていないので動かさなかった部品: " + "、".join(r["つながっていない"])
    print(msg)
    rs.MessageBox(msg, 0, "分解図")


def main():
    names = view_names()
    target = None
    if names:
        what = ask("どうしますか？", ["新しく作る", "作り直す"])
        if what is None:
            return
        if what == "作り直す":
            target = ask("作り直す分解図を選んでください", names)
            if target is None:
                return
            how = ask("何を作り直しますか？", ["線画だけ作り直す", "選び直して全部作り直す"])
            if how is None:
                return
            if how == "線画だけ作り直す":
                if not solid_ids(target):
                    rs.MessageBox("分解図の立体がありません。", 0, "分解図")
                    return
                n = redraw(target)
                msg = "{}：線画を作り直しました。".format(target) if n else "{}：線画を作れませんでした。".format(target)
                print(msg)
                rs.MessageBox(msg, 0, "分解図")
                return
    parts = pick_parts()
    if not parts:
        return
    name = target or ask_name(names)
    if not name:
        return
    rs.EnableRedraw(False)
    try:
        r = rebuild(name, parts) if target else make_view(name, parts)
    finally:
        rs.EnableRedraw(True)
    report(name, r)


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("分解図", main)
