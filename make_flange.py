#! python3
# -*- coding: utf-8 -*-
"""JIS B 2220 のフランジ（5K・10K は SOP と BL、16K・20K は SOH と BL）を作る

使い方:
  1. 圧力・形式・呼び径を選ぶ（前回選んだものが初めの値になる）
  2. 置く点をクリック（ガスケットが当たる面の中心になる）
  3. 向きをクリック（ガスケットが当たる面がこの向きを向く。Enter なら作業平面の上向き）
寸法は同じフォルダの jis_flange_b2220.csv（ベンカン「JIS B 2220:2012 フランジ基準寸法」より）を使う。
ボルト穴は中心線をまたいで振り分けて並べる。面取り・すみ肉の丸みは描かない。
"""
import csv
import math
import os

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import Brep, Circle, Cylinder, Line, Plane, Point3d, PolylineCurve, RevSurface, Transform, Vector3d

HERE = os.path.dirname(os.path.abspath(__file__))
TABLE = os.path.join(HERE, "jis_flange_b2220.csv")
PRESSURES = ["5K", "10K", "16K", "20K"]
NOT_SOLD = ("90", "175", "225")  # 規格にはあるがほぼ売っていない呼び径。表には残し、一覧に出さない


def num(s):
    return float(s) if s not in ("", None) else None


def load_table(path=TABLE):
    """[{圧力, 形式, 呼び径, D, C, h, ボルト本数, ねじ, d0, t, a, b, T}, ...]（寸法は数値）"""
    rows = []
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            for k in ("D", "C", "h", "d0", "t", "a", "b", "T"):
                r[k] = num(r[k])
            r["ボルト本数"] = int(r["ボルト本数"])
            rows.append(r)
    return rows


def find_row(rows, pressure, kind, size):
    for r in rows:
        if r["圧力"] == pressure and r["形式"] == kind and r["呼び径"] == str(size):
            return r
    return None


def hole_angles(n):
    """ボルト穴の角度（度）。中心線をまたいで振り分ける"""
    return [360.0 / n * (i + 0.5) for i in range(n)]


def build_flange(row, tol=None):
    """原点にガスケットが当たる面、+Z 向き。板は Z=-t〜0、ハブは Z=-T まで"""
    tol = tol or sc.doc.ModelAbsoluteTolerance
    R, t = row["D"] / 2.0, row["t"]
    pts = [(0, 0), (R, 0), (R, -t)]
    if row["形式"] == "SOH":
        pts += [(row["b"] / 2.0, -t), (row["a"] / 2.0, -row["T"]), (0, -row["T"])]
    else:
        pts += [(0, -t)]
    crv = PolylineCurve([Point3d(x, 0, z) for x, z in pts])
    rev = RevSurface.Create(crv, Line(Point3d(0, 0, 0), Point3d(0, 0, 1)))
    body = Brep.CreateFromRevSurface(rev, False, False)
    body.Faces.SplitKinkyFaces()
    if body.SolidOrientation == Rhino.Geometry.BrepSolidOrientation.Inward:
        body.Flip()
    depth = row["T"] if row["形式"] == "SOH" else t
    cutters = []
    if row["d0"]:
        cutters.append(Cylinder(Circle(Plane(Point3d(0, 0, -depth - 1), Vector3d.ZAxis), row["d0"] / 2.0), depth + 2).ToBrep(True, True))
    for ang in hole_angles(row["ボルト本数"]):
        a = math.radians(ang)
        c = Point3d(row["C"] / 2.0 * math.cos(a), row["C"] / 2.0 * math.sin(a), -t - 1)
        cutters.append(Cylinder(Circle(Plane(c, Vector3d.ZAxis), row["h"] / 2.0), t + 2).ToBrep(True, True))
    out = Brep.CreateBooleanDifference([body], cutters, tol)
    if not out or len(out) != 1:
        return None
    return out[0]


def place_plane(origin, direction):
    """ガスケット面の中心と向きから、フランジを置く平面。作業平面の上向きなら作業平面の X 軸にそろえる"""
    cplane = sc.doc.Views.ActiveView.ActiveViewport.ConstructionPlane()
    n = Vector3d(direction)
    n.Unitize()
    if n.IsParallelTo(cplane.ZAxis, 1e-6) != 0:
        x = cplane.XAxis if n * cplane.ZAxis > 0 else -cplane.XAxis
        return Plane(origin, x, Vector3d.CrossProduct(n, x))
    return Plane(origin, n)


def add_flange(row, plane):
    brep = build_flange(row)
    if brep is None:
        return None
    brep.Transform(Transform.PlaneToPlane(Plane.WorldXY, plane))
    oid = sc.doc.Objects.AddBrep(brep)
    rs.SetUserText(oid, "分類", "フランジ")
    rs.SetUserText(oid, "サイズ", "{} {}A".format(row["圧力"], row["呼び径"]))
    rs.SetUserText(oid, "型番", "JIS B 2220 {}".format(row["形式"]))
    return oid


def choose(rows):
    last = sc.sticky.get("make_flange_last", ("10K", "SOP", "50"))
    p = rs.ListBox(PRESSURES, "呼び圧力を選んでください", "フランジを作る", last[0])
    if not p:
        return None
    kinds = []
    for r in rows:
        if r["圧力"] == p and r["形式"] not in kinds:
            kinds.append(r["形式"])
    names = {"SOP": "SOP（差込み溶接・ハブなし）", "SOH": "SOH（差込み溶接・ハブ付き）", "BL": "BL（ふた）"}
    k = rs.ListBox([names[x] for x in kinds], "形式を選んでください", "フランジを作る",
                   names.get(last[1]) if last[1] in kinds else None)
    if not k:
        return None
    k = kinds[[names[x] for x in kinds].index(k)]
    sizes = [r["呼び径"] + "A" for r in rows if r["圧力"] == p and r["形式"] == k and r["呼び径"] not in NOT_SOLD]
    s = rs.ListBox(sizes, "呼び径を選んでください", "フランジを作る", last[2] + "A" if last[2] + "A" in sizes else None)
    if not s:
        return None
    s = s[:-1]
    sc.sticky["make_flange_last"] = (p, k, s)
    return find_row(rows, p, k, s)


def get_direction(origin):
    gp = Rhino.Input.Custom.GetPoint()
    gp.SetCommandPrompt("ガスケットが当たる面の向きをクリック（Enter で作業平面の上向き）")
    gp.SetBasePoint(origin, True)
    gp.DrawLineFromPoint(origin, True)
    gp.AcceptNothing(True)
    res = gp.Get()
    if res == Rhino.Input.GetResult.Nothing:
        return sc.doc.Views.ActiveView.ActiveViewport.ConstructionPlane().ZAxis
    if res != Rhino.Input.GetResult.Point:
        return None
    v = gp.Point() - origin
    if v.Length < sc.doc.ModelAbsoluteTolerance:
        return sc.doc.Views.ActiveView.ActiveViewport.ConstructionPlane().ZAxis
    return v


def make_flange():
    rows = load_table()
    row = choose(rows)
    if row is None:
        print("取り消しました。")
        return
    origin = rs.GetPoint("置く点をクリック（ガスケットが当たる面の中心）")
    if origin is None:
        print("取り消しました。")
        return
    direction = get_direction(origin)
    if direction is None:
        print("取り消しました。")
        return
    oid = add_flange(row, place_plane(origin, direction))
    if oid is None:
        print("フランジの形を作れませんでした（{} {} {}A）。".format(row["圧力"], row["形式"], row["呼び径"]))
        return
    sc.doc.Views.Redraw()
    print("完了: {} {} {}A のフランジを作りました（外径 {:g}・厚さ {:g}・ボルト穴 {}-φ{:g}）。".format(
        row["圧力"], row["形式"], row["呼び径"], row["D"], row["t"], row["ボルト本数"], row["h"]))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("フランジ", make_flange)
