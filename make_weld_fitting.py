#! python3
# -*- coding: utf-8 -*-
"""突合せ溶接式の管継手（90°エルボ ロング・同心レジューサ・同径チーズ・異径チーズ）を作る

使い方:
  1. 材質・継手の種類・呼び径・呼び厚さを選ぶ（前回選んだものが初めの値になる）
  2. 口（管とつなぐ端）の中心をクリック。レジューサは大きい側の口、チーズは通しの口がここに来る
  3. 継手が伸びていく向きをクリック（Enter なら作業平面の上向き）
  4. エルボは曲がる先、チーズは枝の向きをクリック（Enter なら自動）
寸法は同じフォルダの weld_fittings.csv（ベンカン機工カタログ・JIS G 3454 の表より）を使う。
溶接用の面取り（開先）は描かない。
レジューサ両端のまっすぐな部分（全長の 15% ずつ）とチーズ外側の付け根の丸み（半径＝枝の厚さ）は、
カタログに数値がないので見た目用の値で描く。
"""
import csv
import math
import os

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import (Brep, Circle, Cylinder, Line, Plane, Point3d, PolylineCurve, RevSurface,
                            Transform, Vector3d)

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, "weld_fittings.csv")
MATERIALS = ["炭素鋼", "ステンレス"]
KINDS = ["90°エルボ（ロング）", "同心レジューサ", "同径チーズ", "異径チーズ"]
CATEGORY = "溶接継手"
NOT_SOLD = ("90", "175", "225")  # 規格にはあるがほぼ売っていない呼び径。表には残し、一覧に出さない（レジューサの小径・チーズの枝も）
STRAIGHT = 0.15                         # レジューサ両端のまっすぐな部分（全長に対する割合・見た目用）
FILLET_STEPS = (1.0, 0.8, 0.6, 0.4, 0.25)  # チーズの付け根の丸み（厚さに掛ける）。付かなければ順に小さくする


def num(s):
    return float(s) if s not in ("", None) else None


def load_table(path=TABLE):
    """[{材質, 呼び厚さ, 呼び径, 外径, 厚さ, F, C, H, レジューサ小径, 異径チーズ枝}, ...]
    異径チーズ枝は {枝管の呼び径: 中心から枝の端面までの距離 M}"""
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            for k in ("外径", "厚さ", "F", "C", "H"):
                r[k] = num(r[k])
            r["レジューサ小径"] = r["レジューサ小径"].split()
            r["異径チーズ枝"] = {b: float(m) for b, m in (x.split(":") for x in r["異径チーズ枝"].split())}
            rows.append(r)
    return rows


def find_row(rows, material, sch, size):
    for r in rows:
        if r["材質"] == material and r["呼び厚さ"] == sch and r["呼び径"] == str(size):
            return r
    return None


def solid(brep):
    """閉じた立体なら外向きにそろえて返す。閉じていなければ None"""
    if brep is None or not brep.IsSolid:
        return None
    if brep.SolidOrientation == Rhino.Geometry.BrepSolidOrientation.Inward:
        brep.Flip()
    return brep


def annulus(plane, ro, ri):
    out = Brep.CreatePlanarBreps([Circle(plane, ro).ToNurbsCurve(), Circle(plane, ri).ToNurbsCurve()],
                                 sc.doc.ModelAbsoluteTolerance)
    return out[0] if out else None


def build_elbow(row, tol=None):
    """口 A：原点・外向き -Z、口 B：(F, 0, F)・外向き +X。曲がりの半径は F"""
    tol = tol or sc.doc.ModelAbsoluteTolerance
    F, ro = row["F"], row["外径"] / 2.0
    ri = ro - row["厚さ"]
    axis = Line(Point3d(F, 0, 0), Point3d(F, 1, 0))
    parts = []
    for r in (ro, ri):
        rev = RevSurface.Create(Circle(Plane.WorldXY, r).ToNurbsCurve(), axis, 0.0, math.pi / 2.0)
        parts.append(Brep.CreateFromRevSurface(rev, False, False))
    cap_a = annulus(Plane.WorldXY, ro, ri)
    cap_b = cap_a.DuplicateBrep()
    cap_b.Transform(Transform.Rotation(math.pi / 2.0, Vector3d.YAxis, Point3d(F, 0, 0)))
    joined = Brep.JoinBreps(parts + [cap_a, cap_b], tol * 10)
    return solid(joined[0]) if joined and len(joined) == 1 else None


def build_reducer(big, small, tol=None):
    """大きい口：原点・外向き -Z、小さい口：(0, 0, H)・外向き +Z。
    両端に全長の STRAIGHT ずつまっすぐな部分（見た目用。カタログに数値なし）、その間が円すい"""
    tol = tol or sc.doc.ModelAbsoluteTolerance
    H = big["H"]
    s = H * STRAIGHT
    R1, R2 = big["外径"] / 2.0, small["外径"] / 2.0
    r1, r2 = R1 - big["厚さ"], R2 - small["厚さ"]
    pts = [(r1, 0), (R1, 0), (R1, s), (R2, H - s), (R2, H), (r2, H), (r2, H - s), (r1, s), (r1, 0)]
    crv = PolylineCurve([Point3d(x, 0, z) for x, z in pts])
    rev = RevSurface.Create(crv, Line(Point3d(0, 0, 0), Point3d(0, 0, 1)))
    body = Brep.CreateFromRevSurface(rev, False, False)
    body.Faces.SplitKinkyFaces()
    return solid(body)


def fillet_saddle(brep, r, tol):
    """付け根の縁（円でも直線でもない縁）に半径 r の丸みを付ける（見た目用）。
    同じ太さの管の付け根は付けにくいので、付かなければ半径を小さくして付け直す。どれもだめなら丸みなし"""
    ids = [e.EdgeIndex for e in brep.Edges if not (e.TryGetCircle(1e-4)[0] or e.IsLinear(1e-6))]
    for k in FILLET_STEPS:
        out = Brep.CreateFilletEdges(brep, ids, [r * k] * len(ids), [r * k] * len(ids),
                                     Rhino.Geometry.BlendType.Fillet, Rhino.Geometry.RailType.RollingBall, tol)
        if out and len(out) == 1 and out[0].IsSolid:
            return out[0]
    return brep


def branch_length(row, small=None):
    """中心から枝の口の端面までの距離。同径なら C、異径なら表の M"""
    return row["C"] if small is None else row["異径チーズ枝"][small["呼び径"]]


def build_tee(row, small=None, tol=None):
    """口 A：原点・外向き -Z、口 B：(0, 0, 2C)・外向き +Z、枝の口：(M, 0, C)・外向き +X。
    small があれば枝はその太さ・厚さ（異径チーズ）、無ければ通しと同じ（同径チーズ、M＝C）"""
    tol = tol or sc.doc.ModelAbsoluteTolerance
    C, ro = row["C"], row["外径"] / 2.0
    ri = ro - row["厚さ"]
    b = small or row
    M = branch_length(row, small)
    bo = b["外径"] / 2.0
    bi = bo - b["厚さ"]
    zc = Plane(Point3d(0, 0, C), Vector3d.XAxis)

    def cyl(plane, r, h):
        return Cylinder(Circle(plane, r), h).ToBrep(True, True)

    run_o = cyl(Plane.WorldXY, ro, 2 * C)
    br_o = cyl(zc, bo, M)
    run_i = cyl(Plane(Point3d(0, 0, -1), Vector3d.ZAxis), ri, 2 * C + 2)
    br_i = cyl(zc, bi, M + 1)
    outer = Brep.CreateBooleanUnion([run_o, br_o], tol)
    if not outer or len(outer) != 1:
        return None
    outer = fillet_saddle(outer[0], b["厚さ"], tol)
    if outer is None:
        return None
    out = Brep.CreateBooleanDifference([outer], [run_i, br_i], tol)
    return solid(out[0]) if out and len(out) == 1 else None


def fitting_ports(kind, big, small=None):
    """作った形（置く前）の口 [(中心, 外向き), ...]。試験用"""
    if kind == KINDS[0]:
        F = big["F"]
        return [(Point3d(0, 0, 0), -Vector3d.ZAxis), (Point3d(F, 0, F), Vector3d.XAxis)]
    if kind == KINDS[1]:
        return [(Point3d(0, 0, 0), -Vector3d.ZAxis), (Point3d(0, 0, big["H"]), Vector3d.ZAxis)]
    C = big["C"]
    return [(Point3d(0, 0, 0), -Vector3d.ZAxis), (Point3d(0, 0, 2 * C), Vector3d.ZAxis),
            (Point3d(branch_length(big, small), 0, C), Vector3d.XAxis)]


def build(kind, big, small=None):
    if kind == KINDS[0]:
        return build_elbow(big)
    if kind == KINDS[1]:
        return build_reducer(big, small)
    return build_tee(big, small if kind == KINDS[3] else None)


def fitting_plane(origin, direction, side=None):
    """口の中心・伸びていく向き・曲がる先（枝）の向きから、継手を置く平面。
    side が無いか向きと平行なら、作業平面の X 軸（だめなら Y 軸）を使う"""
    z = Vector3d(direction)
    z.Unitize()
    cands = [side] if side is not None else []
    cplane = sc.doc.Views.ActiveView.ActiveViewport.ConstructionPlane()
    cands += [cplane.XAxis, cplane.YAxis]
    for v in cands:
        x = Vector3d(v) - z * (Vector3d(v) * z)
        if x.Length > 1e-6:
            x.Unitize()
            return Plane(origin, x, Vector3d.CrossProduct(z, x))
    return None


def size_text(big, small=None):
    if small is not None:
        return "{} {}A×{}A".format(big["呼び厚さ"], big["呼び径"], small["呼び径"])
    return "{} {}A".format(big["呼び厚さ"], big["呼び径"])


def add_fitting(kind, big, small, plane):
    brep = build(kind, big, small)
    if brep is None:
        return None
    brep.Transform(Transform.PlaneToPlane(Plane.WorldXY, plane))
    oid = sc.doc.Objects.AddBrep(brep)
    rs.SetUserText(oid, "分類", CATEGORY)
    rs.SetUserText(oid, "サイズ", size_text(big, small))
    rs.SetUserText(oid, "型番", "突合せ溶接式 " + kind)
    rs.SetUserText(oid, "材質", big["材質"])
    return oid


def sizes_for(rows, material, kind):
    """選べる呼び径の表示名と (大径, 小径) の組"""
    seen, out = set(), []
    for r in rows:
        if r["材質"] != material:
            continue
        if kind == KINDS[1]:
            pairs = [(r["呼び径"], s) for s in r["レジューサ小径"]]
        elif kind == KINDS[3]:
            pairs = [(r["呼び径"], s) for s in r["異径チーズ枝"]]
        else:
            pairs = [(r["呼び径"], None)]
        for p in pairs:
            if p[0] in NOT_SOLD or p[1] in NOT_SOLD:
                continue
            if p not in seen:
                seen.add(p)
                out.append(p)
    out.sort(key=lambda p: (int(p[0]), -int(p[1] or 0)))
    return [("{}A×{}A".format(*p) if p[1] else p[0] + "A", p) for p in out]


def schedules_for(rows, material, pair):
    """その呼び径で選べる呼び厚さ（レジューサ・異径チーズは小径側にも同じ呼び厚さがあるものだけ）"""
    out = []
    for r in rows:
        if r["材質"] != material or r["呼び径"] != pair[0]:
            continue
        if pair[1] and find_row(rows, material, r["呼び厚さ"], pair[1]) is None:
            continue
        out.append(r["呼び厚さ"])
    return out


def choose(rows):
    last = sc.sticky.get("make_weld_fitting_last", ("炭素鋼", KINDS[0], "50A", "Sch40"))
    title = "溶接継手を作る"
    m = rs.ListBox(MATERIALS, "材質を選んでください", title, last[0])
    if not m:
        return None
    k = rs.ListBox(KINDS, "継手の種類を選んでください", title, last[1])
    if not k:
        return None
    sizes = sizes_for(rows, m, k)
    names = [s[0] for s in sizes]
    s = rs.ListBox(names, "呼び径を選んでください", title, last[2] if last[2] in names else None)
    if not s:
        return None
    pair = sizes[names.index(s)][1]
    schs = schedules_for(rows, m, pair)
    h = rs.ListBox(schs, "呼び厚さを選んでください", title, last[3] if last[3] in schs else None)
    if not h:
        return None
    sc.sticky["make_weld_fitting_last"] = (m, k, s, h)
    big = find_row(rows, m, h, pair[0])
    small = find_row(rows, m, h, pair[1]) if pair[1] else None
    return k, big, small


def get_vector(origin, prompt, base_dir=None):
    """向きをクリックしてもらう。Enter なら "enter"、Esc なら None"""
    gp = Rhino.Input.Custom.GetPoint()
    gp.SetCommandPrompt(prompt)
    gp.SetBasePoint(origin, True)
    gp.DrawLineFromPoint(origin, True)
    gp.AcceptNothing(True)
    res = gp.Get()
    if res == Rhino.Input.GetResult.Nothing:
        return "enter"
    if res != Rhino.Input.GetResult.Point:
        return None
    v = gp.Point() - origin
    if v.Length < sc.doc.ModelAbsoluteTolerance:
        return "enter"
    return v


def make_weld_fitting():
    rows = load_table()
    picked = choose(rows)
    if picked is None:
        print("取り消しました。")
        return
    kind, big, small = picked
    what = {KINDS[1]: "大きい側の口", KINDS[2]: "通しの口", KINDS[3]: "通しの口"}.get(kind, "口")
    origin = rs.GetPoint("置く点をクリック（{}の中心）".format(what))
    if origin is None:
        print("取り消しました。")
        return
    d = get_vector(origin, "継手が伸びていく向きをクリック（Enter で作業平面の上向き）")
    if d is None:
        print("取り消しました。")
        return
    if isinstance(d, str):
        d = sc.doc.Views.ActiveView.ActiveViewport.ConstructionPlane().ZAxis
    side = None
    if kind != KINDS[1]:
        word = "曲がる先" if kind == KINDS[0] else "枝"
        side = get_vector(origin, "{}の向きをクリック（Enter で自動）".format(word))
        if side is None:
            print("取り消しました。")
            return
        if isinstance(side, str):
            side = None
        elif (Vector3d(side) - d * (Vector3d(side) * d / (d * d))).Length < sc.doc.ModelAbsoluteTolerance:
            print("{}が伸びていく向きと同じ線の上なので、自動で決めました。".format(word))
            side = None
    plane = fitting_plane(origin, d, side)
    oid = add_fitting(kind, big, small, plane)
    if oid is None:
        print("継手の形を作れませんでした（{} {} {}）。".format(big["材質"], kind, size_text(big, small)))
        return
    sc.doc.Views.Redraw()
    print("完了: {} {} {} を作りました（外径 {:g}・厚さ {:g}）。".format(
        big["材質"], kind, size_text(big, small), big["外径"], big["厚さ"]))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("溶接継手", make_weld_fitting)
