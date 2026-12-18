#! python3
# -*- coding: utf-8 -*-
"""部品の口どうしをクリックして、部品を向きごと合わせてつなぐ

使い方:
  1. 置いてある部品の、つなぎたい口の近くをクリック
  2. 動かす部品の、つなぎたい口の近くをクリック → 口と口が向かい合う位置に移る
  3. 必要なら「回転90」「角度指定」「反転」で向きを直して Enter（Esc で元に戻す）
口は部品の形から自動で見つけ、クリックした場所にいちばん近い口を使う。
口の丸い縁を直接クリックした場合は、その縁を口として使う。
動かす部品がグループなら、グループごと動く。その部品の型番の引出線も一緒に動く。
フランジ同士（両方の口の面にボルト穴が並ぶ）なら、ボルト穴をそろえ、ガスケットの厚さを聞いてその分離して置く。
溶接継手（make_weld_fitting で作った物）は、外径と内径の縁 2 本だけの口も見つける。
ボールバルブのようにブロックで入っている部品も、中身から口を見つけてつなぐ。
管用テーパねじのおねじとめねじ（部品の情報の分類・サイズで判定）は、3 山ねじ込んだ位置に置く。
"""
import math
import re

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import Plane, Point3d, Transform, Vector3d

# 口とみなす、同じ軸に並ぶ丸い縁の最少本数。
# 本物の口は 8 本以上並ぶ。六角ナットの角の面取りは円弧 2 本だけなので、これで除く。
MIN_CIRCLES = 4

# JIS B 0203 管用テーパねじ：呼び → (外径 D, 内径 D1, ピッチ P, 基準の長さ a)（mm）
# D・D1・P：1/8〜1 は長野計器 技術資料の JIS B 0203 抜粋表、1 1/4〜2 は OSG 技術資料 T-3 の表（2026-12-04 確認）
# a：NBK・ミスミの JIS B 0203 抜粋表（tube_route.THREAD_PIPES と同じ値）
TAPER_THREADS = {
    "1/8": (9.728, 8.566, 0.9071, 3.97), "1/4": (13.157, 11.445, 1.3368, 6.01), "3/8": (16.662, 14.950, 1.3368, 6.35),
    "1/2": (20.955, 18.631, 1.8143, 8.16), "3/4": (26.441, 24.117, 1.8143, 9.53), "1": (33.249, 30.291, 2.3091, 10.39),
    "1 1/4": (41.910, 38.952, 2.3091, 12.70), "1 1/2": (47.803, 44.845, 2.3091, 12.70), "2": (59.614, 56.656, 2.3091, 15.88),
}


def engage_length(size):
    """管用テーパねじ（R おねじ と Rc めねじ）の呼び size で、おねじをねじ込む長さ（mm）＝ 基準の長さ a"""
    return TAPER_THREADS[size][3]
# 部品の情報「分類」から、ねじの口がおねじかめねじか（異径ブッシングは大きい呼びがおねじ、小さい呼びがめねじ）
MALE_KINDS = ("異径ニップル", "六角ニップル", "プラグ", "チューブ継手", "管", "圧力センサ")  # 管：tube_route.py で作る両端おねじの SGP 管
FEMALE_KINDS = ("ソケット", "エルボ", "チーズ", "クロス", "キャップ", "ユニオン", "フランジ", "ボールバルブ", "グローブバルブ")


def dot(a, b):
    return a.X * b.X + a.Y * b.Y + a.Z * b.Z


def unit(v):
    return v / v.Length


def circle_tol():
    # STEP の縁は真円からわずかにずれていることがあるので、許容差を少し広げる
    return max(sc.doc.ModelAbsoluteTolerance * 10, 0.01)


def part_ids(owner_id):
    """クリックした物と同じグループの物すべて（グループでなければその物だけ）"""
    ids = [owner_id]
    for g in rs.ObjectGroups(owner_id) or []:
        for m in rs.ObjectsByGroup(g) or []:
            if m not in ids:
                ids.append(m)
    return ids


def part_center(ids):
    bbox = rs.BoundingBox(ids)
    return rs.PointDivide(rs.PointAdd(bbox[0], bbox[6]), 2.0)


def circle_info(crv):
    """丸い縁なら (中心, 面の向き, 半径)、そうでなければ None"""
    ok, circle = crv.TryGetCircle(circle_tol())
    if ok:
        return circle.Center, circle.Normal, circle.Radius
    ok, arc = crv.TryGetArc(circle_tol())
    if ok:
        return arc.Center, arc.Plane.Normal, arc.Radius
    return None


def circle_of(crv):
    """丸い縁なら (中心, 面の向き)、そうでなければ None"""
    c = circle_info(crv)
    return (c[0], c[1]) if c else None


def planar_dist(a, b, n):
    """軸 n に垂直な面に映したときの、2点の距離"""
    v = b - a
    return (v - n * dot(v, n)).Length


def port_from_curve(crv, center_of_part):
    """丸い縁から（口の中心, 部品の外へ向かう向き）を求める。丸でなければ None"""
    c = circle_of(crv)
    if c is None:
        return None
    center, normal = c[0], unit(c[1])
    # 部品の中心から口へ向かう側を「外向き」とする
    if dot(center - center_of_part, normal) < 0:
        normal = normal * -1.0
    return center, normal


def add_breps(g, xform, out):
    """Brep にして out に足す。ブロック（ボールバルブなど）は中身を入れ子までたどり、置かれた位置に動かして足す"""
    if isinstance(g, Rhino.Geometry.InstanceReferenceGeometry):
        idef = sc.doc.InstanceDefinitions.FindId(g.ParentIdefId)
        for o in (idef.GetObjects() if idef else []):
            add_breps(o.Geometry, xform * g.Xform, out)
        return
    if isinstance(g, Rhino.Geometry.Brep):
        b = g
    elif isinstance(g, Rhino.Geometry.Extrusion):
        b = g.ToBrep()
    else:
        return
    if not xform.IsIdentity:
        b = b.DuplicateBrep()
        b.Transform(xform)
    out.append(b)


def breps_of(ids):
    out = []
    for oid in ids:
        add_breps(rs.coercegeometry(oid), Transform.Identity, out)
    return out


def canon(n):
    """向きの符号をそろえる（同じ軸を同じ向きで比べるため）"""
    n = unit(n)
    for c in (n.X, n.Y, n.Z):
        if abs(c) > 1e-9:
            return n if c > 0 else n * -1.0
    return n


def min_circles_for(ids):
    """溶接継手（make_weld_fitting で作った物）の口は外径と内径の縁 2 本だけなので、2 本で口とみなす"""
    return 2 if any(rs.GetUserText(i, "分類") == "溶接継手" for i in ids) else MIN_CIRCLES


def expected_ports(kind):
    """部品の情報「分類」から決まる口の数。決まらない物（溶接継手・計器など）は None"""
    if "バルブ" in kind:
        return 2
    if "クロス" in kind:
        return 4
    if "ティー" in kind or "チーズ" in kind:
        return 3
    if "キャップ" in kind or "プラグ" in kind:
        return 1
    if kind.startswith(("チューブ継手", "ねじ込み継手")):
        return 2
    return None


def trim_ports(ids, breps, ports):
    """見つけた口が分類から決まる数より多いとき、余分を外す（キャップの頭、エルボ横の丸い座、ワンタッチ継手の横の細い穴など）。
    ねじと読める口を先に残し、次に穴の入口（奥が中身で詰まっていない）、次に内径の太い口を残す。
    プラグは差し込む側が頭より細いので、ねじと読める口の次は外径の細い口を残す"""
    kind = rs.GetUserText(ids[0], "分類") or ""
    want = expected_ports(kind)
    if want is None or len(ports) <= want:
        return ports
    plug = "プラグ" in kind and "バルブ" not in kind

    def score(i):
        q = ports[i]
        din, dout = section_diameters(breps, q) or (0.0, 0.0)
        th = thread_of(ids, q) is not None
        return (th, -dout) if plug else (th, is_opening(breps, q[0], q[1]), din)

    keep = sorted(sorted(range(len(ports)), key=score, reverse=True)[:want])
    return [ports[i] for i in keep]


def detect_ports(breps, min_circles=MIN_CIRCLES, ids=None):
    """部品の口を [(中心, 外向き), ...] で返す。
    同じ軸に並ぶ丸い縁のうち、その縁が付いている物（Brep）のいちばん端にあるものを口とみなす。
    部品全体の端で見ると、ボールバルブのハンドルのように管の向きへ長く伸びた物があるとき片側の口を落とすため。
    ids（部品の物）を渡すと、分類から決まる数より多い口を trim_ports で外す"""
    bb = Rhino.Geometry.BoundingBox.Empty
    for b in breps:
        bb = Rhino.Geometry.BoundingBox.Union(bb, b.GetBoundingBox(True))
    size = bb.Diagonal.Length
    end_tol = size * 0.01
    groups = []
    for bi, b in enumerate(breps):
        for e in b.Edges:
            c = circle_info(e)
            if c is None:
                continue
            center, n = c[0], canon(c[1])
            p = center - n * dot(Vector3d(center), n)  # 軸の上の基準点
            t = dot(Vector3d(center), n)               # 軸に沿った位置
            for g in groups:
                if abs(dot(g["n"], n)) > 0.9999 and g["p"].DistanceTo(p) < size * 0.002:
                    # 軸がほぼ座標軸に沿うと、ごくわずかなずれで canon の符号が縁ごとに逆になる。位置はまとまりの向きで数える
                    g["ts"].append((dot(Vector3d(center), g["n"]), bi))
                    g["r"] = max(g["r"], c[2])
                    break
            else:
                groups.append({"n": n, "p": p, "ts": [(t, bi)], "r": c[2]})
    ports = []
    for g in groups:
        if len(g["ts"]) < min_circles:
            continue
        n = g["n"]
        tmax = max(t for t, _ in g["ts"])
        tmin = min(t for t, _ in g["ts"])
        exts = {}
        for t, bi in g["ts"]:
            if (abs(t - tmax) <= end_tol or abs(t - tmin) <= end_tol) and bi not in exts:
                exts[bi] = axis_extent([breps[bi]], n)
        hi = any(abs(tmax - exts[bi][1]) <= end_tol for t, bi in g["ts"] if abs(t - tmax) <= end_tol)
        lo = any(abs(tmin - exts[bi][0]) <= end_tol for t, bi in g["ts"] if abs(t - tmin) <= end_tol)
        if hi != lo:
            # 片側だけ端にあるとき：Swagelok の 40G ボールバルブなどは、本体と1つの物になったハンドルが片側の口の外へはみ出す。
            # 軸のまわりの面だけで見て、もう片側も端にあり、そこが穴の入口なら口にする（キャップの閉じた側・ハンドルの端は除く）
            emin, emax = near_axis_extent(breps, g["p"], n, g["r"])
            hi = hi or (abs(tmax - emax) <= end_tol and is_opening(breps, g["p"] + n * tmax, n))
            lo = lo or (abs(tmin - emin) <= end_tol and is_opening(breps, g["p"] + n * tmin, n * -1.0))
        if hi:
            ports.append((g["p"] + n * tmax, n))
        if lo:
            ports.append((g["p"] + n * tmin, n * -1.0))
    # フランジの面（ボルト穴の端）が部品の端にあれば口にする。穴のない BL もこれで口になる
    for f in find_flanges(breps):
        n = f["n"]
        emin, emax = axis_extent(breps, n)
        cands = []
        if abs(f["t1"] - emax) <= end_tol:
            cands.append((f["p"] + n * f["t1"], n))
        if abs(f["t0"] - emin) <= end_tol:
            cands.append((f["p"] + n * f["t0"], n * -1.0))
        for c in cands:
            if not any(q[0].DistanceTo(c[0]) < end_tol and dot(q[1], c[1]) > 0.9999 for q in ports):
                ports.append(c)
    # 口が1つも見つからないとき：グローブバルブ GBUCL8A〜15A は、本体と1つの物になったハンドルが管の向きへはみ出すので、
    # 軸のまわりの面だけで端を見て、両端とも端にある通り道を口にする
    if not ports:
        for g in groups:
            if len(g["ts"]) < min_circles:
                continue
            n = g["n"]
            tmax = max(t for t, _ in g["ts"])
            tmin = min(t for t, _ in g["ts"])
            emin, emax = near_axis_extent(breps, g["p"], n, g["r"])
            if abs(tmax - emax) <= end_tol and abs(tmin - emin) <= end_tol:
                ports.append((g["p"] + n * tmax, n))
                ports.append((g["p"] + n * tmin, n * -1.0))
    if ids is not None:
        ports = trim_ports(ids, breps, ports)
    return ports


def is_opening(breps, center, out):
    """口の中心のすぐ奥（0.5 mm）が中身で埋まっていなければ、穴の入口とみなす"""
    tol = sc.doc.ModelAbsoluteTolerance
    return not any(b.IsSolid and b.IsPointInside(center - out * 0.5, tol, False) for b in breps)


def axis_extent(breps, n):
    """部品が軸 n に沿ってどこからどこまであるか（原点からの位置で）"""
    to_axis = Transform.PlaneToPlane(Plane(Point3d.Origin, n), Plane.WorldXY)
    emin, emax = 1e18, -1e18
    for b in breps:
        bx = b.GetBoundingBox(to_axis)
        emin, emax = min(emin, bx.Min.Z), max(emax, bx.Max.Z)
    return emin, emax


def near_axis_extent(breps, p, n, radius):
    """軸（p を通り向き n）から radius 以内にかかる面だけで見た、軸に沿った部品の範囲"""
    to_axis = Transform.PlaneToPlane(Plane(Point3d.Origin, n), Plane.WorldXY)
    a = to_axis * Point3d(p)
    emin, emax = 1e18, -1e18
    for b in breps:
        for f in b.Faces:
            bx = f.DuplicateFace(False).GetBoundingBox(to_axis)
            dx = max(bx.Min.X - a.X, 0.0, a.X - bx.Max.X)
            dy = max(bx.Min.Y - a.Y, 0.0, a.Y - bx.Max.Y)
            if dx * dx + dy * dy < radius * radius:
                emin, emax = min(emin, bx.Min.Z), max(emax, bx.Max.Z)
    return emin, emax


def find_flanges(breps):
    """ボルト穴の並び（同じ径の穴が3つ以上、1つの円の上に等間隔）を探す。
    戻り値 [{"n": 軸の向き, "p": 軸の上の点, "C": 中心円の径, "h": 穴の径, "count": 本数,
            "holes": [穴の軸の上の点], "t0", "t1": 穴の両端の軸に沿った位置（t0 < t1）}, ...]
    p・holes は原点を通り n に垂直な面の上の点。面の位置は p + n * t で表す"""
    tol = max(circle_tol() * 5, 0.05)
    lines = []
    for b in breps:
        for e in b.Edges:
            c = circle_info(e)
            if c is None:
                continue
            n, r = canon(c[1]), c[2]
            p = c[0] - n * dot(Vector3d(c[0]), n)
            t = dot(Vector3d(c[0]), n)
            for g in lines:
                if abs(dot(g["n"], n)) > 0.9999 and g["p"].DistanceTo(p) < tol and abs(g["r"] - r) < tol:
                    g["ts"].append(t)
                    break
            else:
                lines.append({"n": n, "p": p, "r": r, "ts": [t]})
    # 1本の穴は両端の2つの縁。同じ軸に縁が4つあれば穴が2つ（両端にフランジのあるバルブなど）
    segs = []
    for g in lines:
        ts = []
        for t in sorted(g["ts"]):
            if not ts or t - ts[-1] > tol:
                ts.append(t)
        for i in range(0, len(ts) - 1, 2):
            segs.append((g, ts[i], ts[i + 1]))
    groups = []
    for s in segs:
        for grp in groups:
            g0, a0, b0 = grp[0]
            if abs(dot(g0["n"], s[0]["n"])) > 0.9999 and abs(g0["r"] - s[0]["r"]) < tol \
                    and abs(a0 - s[1]) < tol and abs(b0 - s[2]) < tol:
                grp.append(s)
                break
        else:
            groups.append([s])
    out = []
    for grp in groups:
        k = len(grp)
        if k < 3:
            continue
        n = grp[0][0]["n"]
        pts = [s[0]["p"] for s in grp]
        cen = Point3d(sum(q.X for q in pts) / k, sum(q.Y for q in pts) / k, sum(q.Z for q in pts) / k)
        ds = [cen.DistanceTo(q) for q in pts]
        if min(ds) < tol or max(ds) - min(ds) > tol:
            continue
        x = unit(pts[0] - cen)
        y = Vector3d.CrossProduct(n, x)
        angs = sorted(math.degrees(math.atan2(dot(q - cen, y), dot(q - cen, x))) % 360.0 for q in pts)
        step = 360.0 / k
        if any(abs((angs[(i + 1) % k] - angs[i]) % 360.0 - step) > 0.5 for i in range(k)):
            continue
        out.append({"n": n, "p": cen, "C": 2.0 * sum(ds) / k, "h": 2.0 * grp[0][0]["r"], "count": k,
                    "holes": pts, "t0": grp[0][1], "t1": grp[0][2]})
    return out


def flange_at_port(breps, port):
    """口の面にボルト穴の端があるフランジ。無ければ None"""
    c, out = port
    for f in find_flanges(breps):
        n = f["n"]
        if abs(dot(n, out)) < 0.9999 or planar_dist(f["p"], c, n) > 0.5:
            continue
        face = f["t1"] if dot(out, n) > 0 else f["t0"]
        if abs(dot(Vector3d(c), n) - face) < 1.0:
            return f
    return None


def align_angle(fixed_f, moving_f, axis):
    """動かす側のボルト穴を、置いてある側の穴にそろえる回転角（ラジアン、axis まわりで最小の角）"""
    def ang(f, q, x, y):
        v = q - f["p"]
        return math.atan2(dot(v, y), dot(v, x))
    v0 = fixed_f["holes"][0] - fixed_f["p"]
    x = unit(v0 - axis * dot(v0, axis))
    y = Vector3d.CrossProduct(axis, x)
    step = 2 * math.pi / fixed_f["count"]
    d = ang(fixed_f, fixed_f["holes"][0], x, y) - ang(moving_f, moving_f["holes"][0], x, y)
    return ((d + step / 2) % step) - step / 2


def nearest_port(ports, pt):
    return min(ports, key=lambda port: port[0].DistanceTo(pt)) if ports else None


def snap_to_auto(port, autos):
    """縁から求めた口が、自動で見つけた口と同じ軸にあれば、その口（部品の端）に置き換える。
    溝や面取りの縁をクリックしても、口の端面で合わせるため"""
    center, n = port
    same_axis = []
    for a in autos:
        v = center - a[0]
        off = v - a[1] * dot(v, a[1])
        if abs(dot(a[1], n)) > 0.9999 and off.Length < max(circle_tol() * 5, 0.05):
            same_axis.append(a)
    return nearest_port(same_axis, center) or port


def circle_edge_at(breps, pt, viewport, pixels=6):
    """画面上でクリック位置から数ピクセル以内にある丸い縁。無ければ None
    （線表示で縁をクリックすると部品全体が選ばれ、点は縁から離れた面の上になるため、画面上の距離で判定する）"""
    click = viewport.WorldToClient(pt)
    best, best_d = None, pixels
    for b in breps:
        for e in b.Edges:
            if circle_of(e) is None:
                continue
            for t in e.DivideByCount(48, True) or []:
                s = viewport.WorldToClient(e.PointAt(t))
                d = ((s.X - click.X) ** 2 + (s.Y - click.Y) ** 2) ** 0.5
                if d <= best_d:
                    best, best_d = e, d
    return best


def perpendicular(v):
    p = Vector3d.CrossProduct(v, Vector3d.XAxis)
    if p.Length < 0.1:
        p = Vector3d.CrossProduct(v, Vector3d.YAxis)
    return unit(p)


def mate_transform(fixed_port, moving_port):
    """動かす口を、置いてある口に向かい合わせる変換"""
    cf, nf = fixed_port
    cm, nm = moving_port
    target = nf * -1.0
    if dot(nm, target) < -0.999999:
        rot = Transform.Rotation(math.pi, perpendicular(nm), cm)
    else:
        rot = Transform.Rotation(nm, target, cm)
    return Transform.Translation(cf - cm) * rot


def leaders_of(ids):
    """その部品の型番を表示している引出線（DimUserText で作ったもの）"""
    want = set(str(i).lower() for i in ids)
    found = []
    for oid in rs.AllObjects() or []:
        if not rs.IsLeader(oid):
            continue
        text = rs.coercerhinoobject(oid).Geometry.PlainTextWithFields or ""
        refs = re.findall(r'UserText\("\{?([0-9A-Fa-f-]{36})\}?"', text)
        if any(r.lower() in want for r in refs):
            found.append(oid)
    return found


def apply(ids, xform):
    for oid in ids:
        sc.doc.Objects.Transform(oid, xform, True)


NOTHING = "nothing"  # pick_part_port で、クリックせずに Enter を押したとき


def pick_part_port(prompt, accept_nothing=False):
    """部品の口の近くをクリックしてもらう。戻り値は (部品のID一覧, (口の中心, 外向き))
    Esc なら None。accept_nothing なら、Enter で NOTHING を返す"""
    ObjectType = Rhino.DocObjects.ObjectType
    while True:
        go = Rhino.Input.Custom.GetObject()
        go.SetCommandPrompt(prompt)
        go.AcceptNothing(accept_nothing)
        go.GeometryFilter = ObjectType.Curve | ObjectType.Surface | ObjectType.PolysrfFilter | ObjectType.Extrusion \
            | ObjectType.InstanceReference
        go.SubObjectSelect = True
        go.EnablePreSelect(False, True)
        go.DeselectAllBeforePostSelect = True
        res = go.Get()
        if accept_nothing and res == Rhino.Input.GetResult.Nothing:
            return NOTHING
        if res != Rhino.Input.GetResult.Object:
            return None
        objref = go.Object(0)
        ids = part_ids(objref.ObjectId)
        breps = breps_of(ids)
        pt = objref.SelectionPoint()
        autos = detect_ports(breps, min_circles_for(ids), ids)
        port = None
        # 丸い縁をクリックしたときは、その縁を口にする（自動で見つけた口と同じ軸なら、その口の端）
        crv = objref.Curve()
        guessed = crv is None
        if guessed:
            crv = circle_edge_at(breps, pt, go.View().ActiveViewport)
        if crv is not None:
            port = port_from_curve(crv, Point3d(*part_center(ids)))
            if port:
                snapped = snap_to_auto(port, autos)
                # 画面上の近さで拾った縁が口の軸に無い（六角ナットの角の面取りなど）なら使わない
                port = None if guessed and autos and snapped is port else snapped
        # それ以外は、クリックした場所にいちばん近い口
        if port is None:
            port = nearest_port(autos, pt)
        if port:
            return ids, port
        print("この部品では口が見つかりませんでした。口の丸い縁を直接クリックしてください。")


def fitting_center(ids, port):
    """継手の中心（芯）。つないだ口の軸の上の点で返す。
    エルボ・チーズなど：口の軸どうしが交わる点。ユニオン・ニップルなど：両端の口の真ん中"""
    c, n = port
    autos = detect_ports(breps_of(ids), min_circles_for(ids), ids)
    for a in autos:
        if abs(dot(a[1], n)) < 0.999:
            ok, t1, t2 = Rhino.Geometry.Intersect.Intersection.LineLine(
                Rhino.Geometry.Line(c, c + n), Rhino.Geometry.Line(a[0], a[0] + a[1]))
            if ok:
                return c + n * t1
    # 口がすべて同じ軸（まっすぐな継手）か、口が見つからない部品
    ts = [0.0] + [dot(a[0] - c, n) for a in autos]
    if len(ts) == 1:
        ts.append(dot(Point3d(*part_center(ids)) - c, n) * 2.0)
    return c + n * ((min(ts) + max(ts)) / 2.0)


def pitch(fixed_center, moving_center, axis):
    """芯々（軸に沿った継手の中心どうしの距離）"""
    return dot(moving_center - fixed_center, axis)


def adjust(ids, center, axis, total, fixed_ids=None, moving_ids=None, gap=0.0, hole_step=None):
    """向き・間隔を調整する。戻り値は (確定したか, すき間)。Esc なら元に戻して (False, 0)
    center, axis は置いてある口の中心と外向き。すき間は口の端面どうしの距離（gap は始めのすき間）
    hole_step（度）があれば「回転90」の代わりに「穴ひとつ分回す」を出す（フランジ同士のとき）"""
    fixed_c = fitting_center(fixed_ids, (center, axis)) if fixed_ids else None
    rot_deg = hole_step or 90.0
    while True:
        go = Rhino.Input.Custom.GetOption()
        go.SetCommandPrompt("向き・間隔を調整（Enter で確定、Esc で元に戻す）")
        go.AcceptNothing(True)
        i_rot = go.AddOption("穴ひとつ分回す" if hole_step else "回転90")
        i_ang = go.AddOption("角度指定")
        i_flip = go.AddOption("反転")
        i_gap = go.AddOption("すき間")
        i_pitch = go.AddOption("芯々") if fixed_c is not None and moving_ids else -99
        res = go.Get()
        if res == Rhino.Input.GetResult.Nothing:
            return True, gap
        if res != Rhino.Input.GetResult.Option:
            ok, inv = total.TryGetInverse()
            if ok:
                apply(ids, inv)
            sc.doc.Views.Redraw()
            return False, 0.0
        idx = go.Option().Index
        moving_port_c = center + axis * gap  # 動かす部品の口の、いまの中心
        if idx == i_rot:
            x = Transform.Rotation(math.radians(rot_deg), axis, center)
        elif idx == i_ang:
            deg = rs.GetReal("軸まわりに回す角度（度）", 45.0)
            if deg is None:
                continue
            x = Transform.Rotation(math.radians(deg), axis, center)
        elif idx == i_flip:
            # 口の向きの判定が逆だったとき用：動かす部品の口の中心で 180 度ひっくり返す
            x = Transform.Rotation(math.pi, perpendicular(axis), moving_port_c)
        elif idx == i_gap:
            d = rs.GetReal("口の端面どうしのすき間（mm、マイナスで食い込ませる）", gap)
            if d is None:
                continue
            x = Transform.Translation(axis * (d - gap))
            gap = d
        elif idx == i_pitch:
            moving_c = fitting_center(moving_ids, (moving_port_c, axis * -1.0))
            now = pitch(fixed_c, moving_c, axis)
            d = rs.GetReal("継手の中心どうしの距離・芯々（mm）", round(now, 3))
            if d is None:
                continue
            x = Transform.Translation(axis * (d - now))
            gap += d - now
        else:
            continue
        apply(ids, x)
        total = x * total
        sc.doc.Views.Redraw()


def section_diameters(breps, port, depth=1.0):
    """口の端面から depth 奥で切った断面の、軸から見た (内径, 外径)。切れなければ None"""
    c, n = port
    plane = Plane(c - n * depth, n)
    rin, rout = 1e18, 0.0
    for b in breps:
        ok, crvs, _ = Rhino.Geometry.Intersect.Intersection.BrepPlane(b, plane, sc.doc.ModelAbsoluteTolerance)
        for crv in (crvs or []) if ok else []:
            for t in crv.DivideByCount(64, True) or []:
                r = planar_dist(c, crv.PointAt(t), n)
                rin, rout = min(rin, r), max(rout, r)
    return (2 * rin, 2 * rout) if rout > 0 else None


def thread_of(ids, port):
    """口が管用テーパねじなら ("おねじ" か "めねじ", 呼び)、そうでなければ None。
    部品の情報（分類・サイズ）で候補をしぼり、端面から 1 mm 奥の断面の径が規格の径に合うかで決める"""
    kind = rs.GetUserText(ids[0], "分類") or ""
    size = rs.GetUserText(ids[0], "サイズ") or ""
    names = re.findall(r"(\d+ \d+/\d+|\d+/\d+|\d+)B\(", size) + re.findall(r"R(\d+/\d+|\d+)", size)
    rc = [s for s in re.findall(r"Rc(\d+/\d+|\d+)", size) if s in TAPER_THREADS]  # Rc はめねじ（R の式には合わない）
    names = [s for s in names if s in TAPER_THREADS] + rc
    breps = breps_of(ids)
    sec = section_diameters(breps, port)
    if not names or sec is None:
        return None
    din, dout = sec
    # プラグは、ねじ側の口が頭側の口より太い。細いほう（頭側）はねじとみなさない
    if "プラグ" in kind:
        others = [section_diameters(breps, q) for q in detect_ports(breps, min_circles_for(ids))]
        if any(o and o[1] > dout + 0.5 for o in others):
            return None
    if rc:  # サイズに Rc（めねじ）と書いてあれば、分類より優先して Rc はめねじ、R はおねじ
        males, females = [s for s in names if s not in rc], rc
    elif "異径ブッシング" in kind:
        big = max(names, key=lambda s: TAPER_THREADS[s][0])
        males, females = [big], [s for s in names if s != big]
    elif any(k in kind for k in MALE_KINDS):
        males, females = names, []
    elif any(k in kind for k in FEMALE_KINDS):
        males, females = [], names
    else:
        return None
    # チューブ継手の、チューブを差す側の口（チューブの外径の穴が開いている）はねじではない
    m = re.search(r"ø([\d.]+)|(\d+/\d+)インチ", size)
    if m and "チューブ継手" in kind:
        if m.group(1):
            tube = float(m.group(1))
        else:
            num, den = m.group(2).split("/")
            tube = 25.4 * float(num) / float(den)
        if -0.1 < din - tube < 0.2 and dout - din > 1.0:  # V-Lok は穴がチューブより約 0.14 mm 太い
            return None
    # おねじ：外径が D より少し小さい（先端の面取り）。V-Lok には D より 0.6 mm ほど太く描かれたものがある
    # めねじ：内径が D1〜D のあいだ
    ok_m = [s for s in males if TAPER_THREADS[s][0] - 3.5 <= dout <= TAPER_THREADS[s][0] + 0.7]
    if ok_m:
        return "おねじ", min(ok_m, key=lambda s: abs(TAPER_THREADS[s][0] - dout))
    ok_f = [s for s in females if TAPER_THREADS[s][1] - 0.5 <= din <= TAPER_THREADS[s][0] + 0.6]
    if ok_f:
        return "めねじ", min(ok_f, key=lambda s: abs(TAPER_THREADS[s][1] - din))
    return None


def thread_insertion(fixed_ids, fixed_port, moving_ids, moving_port):
    """おねじとめねじの組なら、ねじ込む長さ（mm）と知らせる文。そうでなければ (0, 文または None)"""
    a, b = thread_of(fixed_ids, fixed_port), thread_of(moving_ids, moving_port)
    if not a or not b or a[0] == b[0]:
        return 0.0, None
    male, female = (a, b) if a[0] == "おねじ" else (b, a)
    if male[1] != female[1]:
        return 0.0, "ねじの呼びが合いません（おねじ R{}、めねじ Rc{}）。ねじ込みはせず、端面を突き合わせた位置にします。".format(
            male[1], female[1])
    d = engage_length(male[1])
    return d, "管用テーパねじ {}：おねじを 基準の長さ a（{:g} mm）ねじ込んだ位置にしました。変えるときは「すき間」で入れ直してください。".format(
        male[1], d)


def connect_parts():
    fixed = pick_part_port("置いてある部品の、つなぎたい口の近くをクリック")
    if not fixed:
        return
    moving = pick_part_port("動かす部品の、つなぎたい口の近くをクリック")
    if not moving:
        return
    if set(map(str, moving[0])) & set(map(str, fixed[0])):
        print("同じ部品が選ばれました。別の部品を選んでください。")
        return
    join(fixed, moving)


def join(fixed, moving):
    """動かす部品の口を、置いてある部品の口につなぐ（向き・間隔の調整まで）。戻り値はつないだか
    fixed, moving は pick_part_port の戻り値。取り消したときは部品を元の位置に戻す"""
    fixed_ids, fixed_port = fixed
    moving_ids, moving_port = moving
    targets = moving_ids + leaders_of(moving_ids)
    xform = mate_transform(fixed_port, moving_port)
    apply(targets, xform)

    # フランジ同士なら、ボルト穴をそろえて、ガスケットの厚さだけ離す
    gap0, hole_step = 0.0, None
    ff = flange_at_port(breps_of(fixed_ids), fixed_port)
    fm = flange_at_port(breps_of(moving_ids), (fixed_port[0], fixed_port[1] * -1.0)) if ff else None
    if ff and fm:
        if ff["count"] == fm["count"] and abs(ff["C"] - fm["C"]) <= 0.5:
            x = Transform.Rotation(align_angle(ff, fm, fixed_port[1]), fixed_port[1], fixed_port[0])
            apply(targets, x)
            xform = x * xform
            hole_step = 360.0 / ff["count"]
        else:
            print("ボルト穴が合いません（相手 {} 本・φ{:g}、こちら {} 本・φ{:g}）。穴はそろえずに続けます。".format(
                ff["count"], round(ff["C"], 1), fm["count"], round(fm["C"], 1)))
        sc.doc.Views.Redraw()
        g = rs.GetReal("ガスケットの厚さ（mm、0 ですき間なし）", sc.sticky.get("connect_parts_gasket", 3.0), 0.0)
        if g is None:
            ok, inv = xform.TryGetInverse()
            if ok:
                apply(targets, inv)
            sc.doc.Views.Redraw()
            print("取り消しました。部品は元の位置に戻りました。")
            return False
        sc.sticky["connect_parts_gasket"] = g
        if g:
            x = Transform.Translation(fixed_port[1] * g)
            apply(targets, x)
            xform = x * xform
            gap0 = g
    else:
        # 管用テーパねじのおねじとめねじなら、決めた山数だけねじ込んだ位置にする
        # 動かす部品はもう移してあるので、口は置いてある口と同じ位置で向きが反対
        d, msg = thread_insertion(fixed_ids, fixed_port, moving_ids, (fixed_port[0], fixed_port[1] * -1.0))
        if msg:
            print(msg)
        if d:
            x = Transform.Translation(fixed_port[1] * -d)
            apply(targets, x)
            xform = x * xform
            gap0 = -d
    sc.doc.Views.Redraw()

    done, gap = adjust(targets, fixed_port[0], fixed_port[1], xform, fixed_ids, moving_ids, gap0, hole_step)
    if done:
        msg = "完了: 部品をつなぎました（{} 個の物を移動）。".format(len(targets))
        if gap:
            msg += " 口の端面どうしのすき間 {:g} mm。".format(round(gap, 3))
        print(msg)
    else:
        print("取り消しました。部品は元の位置に戻りました。")
    return done


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("部品をつなぐ", connect_parts)
