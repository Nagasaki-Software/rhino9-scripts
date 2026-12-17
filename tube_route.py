#! python3
# -*- coding: utf-8 -*-
"""継手の口から口まで、曲げ付きのチューブを作る（Swagelok のチューブ継手用）

使い方:
  1. 始まりの継手の、チューブを差す口の近くをクリック
  2. 終わりの継手の口の近くをクリック（Enter なら継手につながず、最後にクリックした点で終わる）
  3. 曲げる角の点を順にクリックして Enter
     - 1つ目の角は、始まりの口の軸の上にしか置けない
     - 最後の角が終わりの口の軸の上にないときは、そこから軸へ直角に曲げる角を自動で足す
     - 2つの口の軸が交わるなら、角をクリックせずに Enter だけで、交点で1回曲げる
     - 交わらないときに角をクリックせず Enter を押すと、直角曲げでつなぐ案を自動で作る
       （「次の案」で切り替え、「手で直す」でクリックに戻る、Enter で作る）
チューブの太さと差し込み深さは継手の形から読み取り、曲げR・最小直管部長さはカタログの表を使う。
作ったチューブには、サイズ・切断長さ・曲げ角度などをユーザーテキストで入れる。

始まりに溶接継手（make_weld_fitting.py で作った物）かフランジ（make_flange.py で作った SOP・SOH）の口を
選んだときは、管を曲げずに、角ごとに 90°ロングエルボを置き、間をまっすぐな管でつなぐ（角は直角だけ）。
管とエルボの太さ・厚さ・材質は、溶接継手の口から weld_fittings.csv の値で決める。
フランジ同士のときは、フランジの呼び径で材質・呼び厚さを選んでもらう。
管はフランジの裏側（SOH はハブの側、SOP はクリックした側）から出し、ガスケットが当たる面から
少し手前（初めの値は管の厚さ）まで差し込んだ長さで作る。

始まりに管用テーパめねじ（Rc）の口を選んだときは、まっすぐ向かい合うめねじの口までを、
両端がおねじ（R）の SGP 管でつなぐ。おねじは両端とも 3 山ねじ込んだ長さにする。
"""
import itertools
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
import System
from Rhino.Geometry import Line, Plane, Point3d, Vector3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口を見つける処理を共用する
import make_weld_fitting as wf  # noqa: E402  溶接継手の表とエルボの形を共用する

IN = 25.4
# サイズ名: (外径 mm, 差し込み深さ D mm, 最小直管部長さ L mm, 曲げR の候補 mm)
#   D: Swagelok カタログ MS-01-140（A-35 ユニオン・エルボの表。2mm だけ A-37 ユニオン・チーの表）
#   L: Swagelok カタログ MS-01-107（G-8）。表に無いサイズは None（点検しない）
#   R: Swagelok ベンダーのカタログ。表に無いサイズは空（実行時に入れてもらう）
SIZES = [
    ("1/16in", IN / 16, 8.6, 12.7, []),
    ("1/8in", IN / 8, 12.7, 18.2, [IN * 9 / 16]),
    ("3/16in", IN * 3 / 16, 13.7, 19.1, []),
    ("1/4in", IN / 4, 15.2, 20.6, [IN * 9 / 16, IN * 3 / 4]),
    ("5/16in", IN * 5 / 16, 16.3, 22.2, [IN * 15 / 16]),
    ("3/8in", IN * 3 / 8, 16.8, 23.8, [IN * 15 / 16]),
    ("1/2in", IN / 2, 22.9, 30.2, [IN * 1.5]),
    ("5/8in", IN * 5 / 8, 24.4, 31.8, []),
    ("3/4in", IN * 3 / 4, 24.4, 31.8, []),
    ("7/8in", IN * 7 / 8, 25.9, 33.3, []),
    ("1in", IN, 31.2, 38.1, []),
    ("1 1/8in", IN * 9 / 8, 31.2, None, []),
    ("1 1/4in", IN * 5 / 4, 41.1, 50.8, []),
    ("1 1/2in", IN * 3 / 2, 50.0, 61.1, []),
    ("2in", IN * 2, 67.6, 82.6, []),
    ("2mm", 2.0, 12.9, None, []),
    ("3mm", 3.0, 12.9, 19.0, [15.0]),
    ("4mm", 4.0, 13.7, None, []),
    ("6mm", 6.0, 15.3, 21.0, [15.0]),
    ("8mm", 8.0, 16.2, 23.0, [24.0]),
    ("10mm", 10.0, 17.2, 25.0, [24.0]),
    ("12mm", 12.0, 22.8, 31.0, [38.0]),
    ("14mm", 14.0, 24.4, 32.0, []),
    ("15mm", 15.0, 24.4, 32.0, []),
    ("16mm", 16.0, 24.4, 32.0, []),
    ("18mm", 18.0, 24.4, 32.0, []),
    ("20mm", 20.0, 26.0, 34.0, []),
    ("22mm", 22.0, 26.0, 34.0, []),
    ("25mm", 25.0, 31.3, 40.0, []),
    ("28mm", 28.0, 36.6, 46.0, []),
    ("30mm", 30.0, 39.6, 50.0, []),
    ("32mm", 32.0, 42.0, 54.0, []),
    ("38mm", 38.0, 49.4, 63.0, []),
    ("50mm", 50.0, 65.0, 80.0, []),
]


# 両端おねじの管：ねじの呼び → (呼び径, SGP 外径 mm, 厚さ mm, 基準の長さ a mm, 有効ねじ部の長さ f mm)
#   外径・厚さ：丸一鋼管 配管用鋼管カタログ（JIS G 3452 SGP）。15A〜50A は weld_fittings.csv の SGP とも同じ
#   a：NBK・ミスミの JIS B 0203 抜粋表。f（基準径の位置から大径側へ）：長野計器の JIS B 0203 抜粋表（1/8〜1）
#   1 1/4〜2 の f は資料が見つからないので None（おねじ部は a の長さだけで描く）
THREAD_PIPES = {
    "1/8": ("6A", 10.5, 2.0, 3.97, 2.5), "1/4": ("8A", 13.8, 2.3, 6.01, 3.7),
    "3/8": ("10A", 17.3, 2.3, 6.35, 3.7), "1/2": ("15A", 21.7, 2.8, 8.16, 5.0),
    "3/4": ("20A", 27.2, 2.8, 9.53, 5.0), "1": ("25A", 34.0, 3.2, 10.39, 6.4),
    "1 1/4": ("32A", 42.7, 3.5, 12.70, None), "1 1/2": ("40A", 48.6, 3.5, 12.70, None),
    "2": ("50A", 60.5, 3.8, 15.88, None),
}


def size_row(name):
    for row in SIZES:
        if row[0] == name:
            return row
    return None


def size_by_od(od):
    """穴の径 od に合うチューブの行。フジキン V-Lok は穴がチューブ外径より約 0.14 mm 太いので、
    外径〜外径＋0.17 mm の穴を認め、いちばん近い外径の行にする"""
    rows = [row for row in SIZES if -0.02 < od - row[1] < 0.17]
    return min(rows, key=lambda row: abs(od - row[1])) if rows else None


def radius_of(crv):
    ok, circle = crv.TryGetCircle(cp.circle_tol())
    if ok:
        return circle.Radius
    ok, arc = crv.TryGetArc(cp.circle_tol())
    return arc.Radius if ok else None


def tube_port(breps, port):
    """チューブを差す口なら (サイズ名, 差し込み深さ D) を返す。そうでなければ None。
    口の端面から 1 mm 以内のいちばん小さい穴がチューブ外径と同じ太さ（V-Lok は 0.14 mm ほど太い）で、
    奥の肩（チューブの先が当たる段）でその穴が細くなる。端面から肩までが D"""
    c, n = port
    rows = []
    for b in breps:
        for e in b.Edges:
            ci = cp.circle_of(e)
            if ci is None:
                continue
            v = ci[0] - c
            off = v - n * cp.dot(v, n)
            if abs(abs(cp.dot(cp.unit(ci[1]), n)) - 1) > 1e-4 or off.Length > 0.05:
                continue
            r = radius_of(e)
            if r:
                rows.append((-cp.dot(v, n), r))  # 端面から奥へ + の深さ
    # V-Lok はナットの入口に面取りがあり、チューブの太さの穴は端面から 0.3〜0.4 mm 奥から始まる
    face = [r for d, r in rows if -0.01 < d < 1.0]
    if not face:
        return None
    r = min(face)
    row = size_by_od(r * 2)
    if row is None:
        return None
    # 穴でなく棒（プラグの差し込み側など）なら、口の中心のすぐ奥が中身で埋まっている
    inside = c - n * 0.5
    if any(b.IsSolid and b.IsPointInside(inside, sc.doc.ModelAbsoluteTolerance, False) for b in breps):
        return None
    # 肩の穴は口の穴と同じ太さ（V-Lok のインチは奥の穴が 0.14 mm ほど太い）
    shoulders = sorted(d for d, rr in rows
                       if d > 1 and -0.01 < rr - r < 0.1
                       and abs(d - row[2]) < row[2] * 0.2  # 肩の深さは表の D に近い（遠い段は別の物）
                       and any(abs(d2 - d) < 0.01 and r2 < r - 0.01 for d2, r2 in rows))
    if not shoulders:
        # Swagelok の 1/2in・12mm のバルブは、チューブの太さの穴が細くならずに奥まで通っていて段が無い。
        # そのときは、表の D とほぼ同じ深さ（0.07 mm 以内）にある同じ太さの縁を肩とみなす
        same = [d for d, rr in rows if abs(rr - r) < 0.01]
        if not any(rr < r - 0.01 for d, rr in rows) and any(d > row[2] + 1 for d in same):
            shoulders = sorted(d for d in same if abs(d - row[2]) < 0.07)
    if not shoulders:
        # フジキンの PUBV-94 などは、穴の奥が段でなく 1〜2 mm のゆるい円すいで少し（半径 0.05〜0.2 mm）細くなる。
        # 表の D の近く（0.2 mm 以内）で円すいが終わり、その手前 3 mm 以内にチューブの太さの縁があれば、終わりを肩とみなす
        shoulders = sorted(d for d, rr in rows
                           if abs(d - row[2]) < 0.2 and 0.05 < r - rr < 0.2
                           and any(d - 3 < d2 < d - 0.5 and -0.03 < r2 - r < 0.1 for d2, r2 in rows))
    if not shoulders:
        return None
    return row[0], shoulders[0]


def pick_port(prompt, allow_enter):
    """継手の口の近くをクリックしてもらう。
    戻り値は (部品のID一覧, (口の中心, 外向き))。Enter なら "enter"、Esc なら None"""
    ObjectType = Rhino.DocObjects.ObjectType
    while True:
        go = Rhino.Input.Custom.GetObject()
        go.SetCommandPrompt(prompt)
        go.GeometryFilter = (ObjectType.Curve | ObjectType.Surface | ObjectType.PolysrfFilter | ObjectType.Extrusion
                             | ObjectType.InstanceReference)  # ボールバルブなどブロックの部品も選べる
        go.SubObjectSelect = True
        go.EnablePreSelect(False, True)
        go.DeselectAllBeforePostSelect = True
        go.AcceptNothing(allow_enter)
        res = go.Get()
        if res == Rhino.Input.GetResult.Nothing:
            return "enter"
        if res != Rhino.Input.GetResult.Object:
            return None
        objref = go.Object(0)
        ids = cp.part_ids(objref.ObjectId)
        breps = cp.breps_of(ids)
        pt = objref.SelectionPoint()
        autos = cp.detect_ports(breps, cp.min_circles_for(ids), ids)
        port = None
        crv = objref.Curve()
        guessed = crv is None
        if guessed:
            crv = cp.circle_edge_at(breps, pt, go.View().ActiveViewport)
        if crv is not None:
            port = cp.port_from_curve(crv, Point3d(*cp.part_center(ids)))
            if port:
                snapped = cp.snap_to_auto(port, autos)
                # 画面上の近さで拾った縁が口の軸に無い（六角ナットの角の面取りなど）なら使わない
                port = None if guessed and autos and snapped is port else snapped
        if port is None:
            port = cp.nearest_port(autos, pt)
        rs.UnselectAllObjects()
        if port:
            return ids, port
        print("この部品では口が見つかりませんでした。口の丸い縁を直接クリックしてください。")


def bend_angle(a, b):
    """曲げ角度（ラジアン）。まっすぐなら 0、直角なら π/2"""
    return Vector3d.VectorAngle(a, b)


def plan_route(start, end, clicked, R, L, elbow=False):
    """チューブの中心線の頂点と点検結果を求める。
    start, end: (口の中心, 外向き, 差し込み深さ D)。end が None なら最後の点で終わる。
    戻り値: dict(vertices=頂点, angles=曲げ角度[度], errors=作れない理由, warnings=注意)"""
    tol = max(sc.doc.ModelAbsoluteTolerance * 10, 0.01)
    cs, ns, ds = start
    errors, warnings = [], []
    corners = [Point3d(p) for p in clicked]
    tail = []
    if end is None:
        if not corners:
            errors.append("終わりの継手を選ばないときは、点を1つ以上クリックしてください。")
            return {"vertices": [], "angles": [], "errors": errors, "warnings": warnings}
        tail = [corners.pop()]
    else:
        ce, ne, de = end
        if not corners:
            ok, t1, t2 = Rhino.Geometry.Intersect.Intersection.LineLine(Line(cs, cs + ns), Line(ce, ce + ne))
            pa, pb = cs + ns * t1, ce + ne * t2
            off = (ce - cs) - ns * cp.dot(ce - cs, ns)
            if abs(cp.dot(ns, ne)) > 0.9999:
                if off.Length < tol and cp.dot(ns, ne) < 0 and cp.dot(ce - cs, ns) > 0:
                    pass  # 向かい合う同じ軸：まっすぐ
                else:
                    errors.append("2つの口の軸が交わらないので、曲げる角の点をクリックしてください。")
            elif ok and pa.DistanceTo(pb) < tol and t1 > 0 and t2 > 0:
                corners = [pa]
            else:
                errors.append("2つの口の軸が交わらないので、曲げる角の点をクリックしてください。")
        else:
            last = corners[-1]
            t = cp.dot(last - ce, ne)
            foot = ce + ne * t
            if t <= tol:
                errors.append("最後の角が、終わりの口より後ろ側にあります。")
            elif foot.DistanceTo(last) > tol:
                corners.append(foot)  # 終わりの口の軸へ曲げる角を足す
        tail = [ce - ne * de]
    if errors:
        return {"vertices": [], "angles": [], "errors": errors, "warnings": warnings}

    if corners:
        t = cp.dot(corners[0] - cs, ns)
        if (corners[0] - (cs + ns * t)).Length > tol:
            errors.append("1つ目の角が、始まりの口の軸の上にありません。")
        elif t <= tol:
            errors.append("1つ目の角が、始まりの口より後ろ側にあります。")

    # まっすぐ並んだ点・重なった点を除く
    vs = [cs - ns * ds]
    for p in corners + tail:
        if p.DistanceTo(vs[-1]) > tol:
            vs.append(p)
    i = 1
    while i < len(vs) - 1:
        a, b = cp.unit(vs[i] - vs[i - 1]), cp.unit(vs[i + 1] - vs[i])
        if bend_angle(a, b) < math.radians(0.1):
            vs.pop(i)
        else:
            i += 1

    angles, tans = [], [0.0]
    for i in range(1, len(vs) - 1):
        th = bend_angle(cp.unit(vs[i] - vs[i - 1]), cp.unit(vs[i + 1] - vs[i]))
        if th > math.radians(179):
            errors.append("{}つ目の角で、ほぼ折り返しています。".format(i))
        angles.append(math.degrees(th))
        tans.append(R * math.tan(th / 2) if th < math.radians(179) else 0.0)
    tans.append(0.0)
    if errors:
        return {"vertices": [], "angles": [], "errors": errors, "warnings": warnings}

    # 隣り合う曲げが重ならないか
    for k in range(len(vs) - 1):
        seg = vs[k].DistanceTo(vs[k + 1])
        if elbow:  # エルボは口の端面より外に置く（フランジに差し込んだ管の部分には置けない）
            if k == 0:
                seg -= ds
            if k == len(vs) - 2 and end is not None:
                seg -= end[2]
        if tans[k] + tans[k + 1] > seg + tol:
            if k == 0:
                where = "始まりの継手と1つ目の角"
            elif k == len(vs) - 2 and end is not None:
                where = "最後の角と終わりの継手"
            elif k == len(vs) - 2:
                where = "最後の角と終わりの点"
            else:
                where = "{}つ目と{}つ目の角".format(k, k + 1)
            if elbow:
                errors.append("{}が近すぎて、エルボが重なります（あと {:.1f} mm 離してください）。".format(
                    where, tans[k] + tans[k + 1] - seg))
            else:
                errors.append("{}が近すぎて、曲げR {:.1f} mm では曲げられません（あと {:.1f} mm 離してください）。".format(
                    where, R, tans[k] + tans[k + 1] - seg))

    # 最小直管部長さ L：チューブの先（継手の肩）から曲げの始まりまで
    if L is not None and len(vs) > 2:
        checks = [("始まり", 0, 1, ds)]
        if end is not None:
            checks.append(("終わり", len(vs) - 1, len(vs) - 2, end[2]))
        for label, k_end, k_corner, d in checks:
            straight = vs[k_end].DistanceTo(vs[k_corner]) - tans[k_corner]
            if straight < L - 0.05:
                need = vs[k_corner].DistanceTo(vs[k_end]) - d + (L - straight)
                warnings.append(
                    "{}の継手のそばの直管部が {:.1f} mm です（最小直管部長さ L＝{:g} mm）。"
                    "口の端面から角まで {:.1f} mm 以上にしてください（いま {:.1f} mm）。".format(
                        label, straight, L, need, vs[k_corner].DistanceTo(vs[k_end]) - d))
    return {"vertices": vs, "angles": angles, "errors": errors, "warnings": warnings}


def make_rail(vs, R):
    """頂点を結んだ折れ線の角を、半径 R の円弧で丸めた中心線"""
    crv = Rhino.Geometry.PolyCurve()
    cur = vs[0]
    for i in range(1, len(vs) - 1):
        a, b = cp.unit(vs[i] - vs[i - 1]), cp.unit(vs[i + 1] - vs[i])
        t = R * math.tan(bend_angle(a, b) / 2)
        p1, p2 = vs[i] - a * t, vs[i] + b * t
        if p1.DistanceTo(cur) > 1e-6:
            crv.Append(Line(cur, p1))
        crv.Append(Rhino.Geometry.Arc(p1, a, p2))
        cur = p2
    if vs[-1].DistanceTo(cur) > 1e-6:
        crv.Append(Line(cur, vs[-1]))
    return crv


def make_tube(rail, od, wall):
    """中心線に沿ったチューブの形。wall が 0 なら中の詰まった棒"""
    tol = sc.doc.ModelAbsoluteTolerance
    atol = sc.doc.ModelAngleToleranceRadians
    cap = Rhino.Geometry.PipeCapMode.Flat
    if 0 < wall < od / 2:
        breps = Rhino.Geometry.Brep.CreateThickPipe(rail, od / 2 - wall, od / 2, False, cap, False, tol, atol)
    else:
        breps = Rhino.Geometry.Brep.CreatePipe(rail, od / 2, False, cap, False, tol, atol)
    return breps[0] if breps else None


def create_tube(route, size, R, wall):
    """チューブを図面に足して、ユーザーテキストを入れる。戻り値は (ID, 切断長さ)"""
    rail = make_rail(route["vertices"], R)
    brep = make_tube(rail, size_row(size)[1], wall)
    if brep is None:
        return None, 0.0
    oid = sc.doc.Objects.AddBrep(brep)
    cut = rail.GetLength()
    rs.ObjectName(oid, "チューブ " + size)
    rs.SetUserText(oid, "分類", "チューブ")
    rs.SetUserText(oid, "サイズ", size)
    rs.SetUserText(oid, "切断長さ(mm)", "{:.1f}".format(cut))
    rs.SetUserText(oid, "曲げ角度(度)", ", ".join("{:g}".format(round(a, 1)) for a in route["angles"]) or "なし")
    rs.SetUserText(oid, "曲げR(mm)", "{:g}".format(round(R, 2)))
    if 0 < wall < size_row(size)[1] / 2:
        rs.SetUserText(oid, "肉厚(mm)", "{:g}".format(wall))
    return oid, cut


def auto_routes(start, end, R, L, elbow=False):
    """2つの口を直角曲げでつなぐ案。曲げの少ない順・短い順に (route, 切断長さ) の一覧を返す。
    各口から、直管部 L を満たす距離だけまっすぐ出た点 A・B を作り、その間を3つの向きの移動でつなぐ"""
    cs, ns, ds = start
    ce, ne, de = end
    tol = max(sc.doc.ModelAbsoluteTolerance * 10, 0.01)

    def leg(d):  # 口の端面から最初の角までの距離（90°曲げで直管部 L を満たす）
        if elbow:
            return max(R, 1.0)  # エルボは口の端面から外に置く
        return max((L - d + R) if L is not None else R - d, 1.0)

    A = cs + ns * leg(ds)
    B = ce + ne * leg(de)
    delta = B - A
    e1 = cp.unit(ns)
    v = ne - e1 * cp.dot(ne, e1)
    if v.Length < 0.01:
        v = delta - e1 * cp.dot(delta, e1)
    e2 = cp.unit(v) if v.Length > tol else cp.perpendicular(e1)
    # 口の向きでそろえた3方向（斜めの段差で曲げが少なくなる）と、図面の X・Y・Z の3方向
    frames = [(e1, e2, Vector3d.CrossProduct(e1, e2)), (Vector3d.XAxis, Vector3d.YAxis, Vector3d.ZAxis)]

    orders = []
    for frame in frames:
        moves = [e * cp.dot(delta, e) for e in frame]
        moves = [m for m in moves if m.Length > tol]
        for perm in itertools.permutations(moves):
            orders.append(list(perm))
            if len(perm) > 1 and perm[0].IsParallelTo(e1) != 0:
                # 始まりの向きの移動を前後に半分ずつ分ける（段差を真ん中に置く案）
                orders.append([perm[0] * 0.5] + list(perm[1:]) + [perm[0] * 0.5])
        if not moves:
            orders.append([])

    found, seen = [], set()
    for order in orders:
        pts, cur = [A], Point3d(A)
        for m in order:
            cur = cur + m
            pts.append(Point3d(cur))
        route = plan_route(start, end, pts, R, L, elbow)
        if route["errors"] or any(abs(a - 90) > 0.01 for a in route["angles"]):
            continue
        key = tuple((round(p.X, 3), round(p.Y, 3), round(p.Z, 3)) for p in route["vertices"])
        if key in seen:
            continue
        seen.add(key)
        found.append((route, make_rail(route["vertices"], R).GetLength()))
    found.sort(key=lambda f: (len(f[0]["angles"]), round(f[1], 3)))
    return found


def choose_auto(cands, R, elbow=False):
    """自動の案を画面に出して選んでもらう。戻り値: ("make", route) / ("edit", route) / None（Esc）"""
    color = System.Drawing.Color.FromArgb(230, 120, 0)
    i = 0
    while True:
        route, length = cands[i]
        show = Rhino.Display.CustomDisplay(True)
        show.AddCurve(make_rail(route["vertices"], R), color, 3)
        sc.doc.Views.Redraw()
        go = Rhino.Input.Custom.GetOption()
        if elbow:
            go.SetCommandPrompt("自動の案 {}/{}：エルボ {} 個・管の長さの合計 {:.1f} mm（Enter で作る）".format(
                i + 1, len(cands), len(route["angles"]), sum(p0.DistanceTo(p1) for p0, p1 in weld_pieces(route["vertices"], R)[0])))
        else:
            go.SetCommandPrompt("自動の案 {}/{}：曲げ {} か所・切断長さ {:.1f} mm（Enter で作る）".format(
                i + 1, len(cands), len(route["angles"]), length))
        go.AcceptNothing(True)
        i_next = go.AddOption("次の案") if len(cands) > 1 else -99
        i_edit = go.AddOption("手で直す")
        res = go.Get()
        show.Dispose()
        sc.doc.Views.Redraw()
        if res == Rhino.Input.GetResult.Nothing:
            return "make", route
        if res != Rhino.Input.GetResult.Option:
            return None
        if go.Option().Index == i_next:
            i = (i + 1) % len(cands)
        elif go.Option().Index == i_edit:
            return "edit", route


def pick_corners(start, end, clicked, R, wall, hint, options=True):
    """曲げる角の点を順にクリックしてもらう。
    戻り値: ("ok", 点, R, 肉厚) / None（Esc）"""
    cs, ns, ds = start
    color = System.Drawing.Color.FromArgb(230, 120, 0)
    opt_r = Rhino.Input.Custom.OptionDouble(R, 0.1, 10000.0)
    opt_w = Rhino.Input.Custom.OptionDouble(wall, 0.0, 1000.0)
    while True:
        gp = Rhino.Input.Custom.GetPoint()
        if not clicked:
            gp.SetCommandPrompt("1つ目の角をクリック（{}、Enter で決定）".format(hint))
            gp.Constrain(Line(cs - ns * 1e5, cs + ns * 1e5))
        else:
            gp.SetCommandPrompt("次の角をクリック（Enter で決定）")
        gp.AcceptNothing(True)
        if options:
            gp.AddOptionDouble("曲げR", opt_r)
            gp.AddOptionDouble("肉厚", opt_w)
        i_undo = gp.AddOption("戻す") if clicked else -99
        tail = [end[0]] if end is not None else []

        def draw(sender, e, base=[cs] + list(clicked), tail=tail):
            pts = base + [e.CurrentPoint] + tail
            for a, b in zip(pts, pts[1:]):
                e.Display.DrawLine(a, b, color, 2)
        gp.DynamicDraw += draw
        res = gp.Get()
        if res == Rhino.Input.GetResult.Point:
            clicked.append(gp.Point())
        elif res == Rhino.Input.GetResult.Option:
            if gp.Option().Index == i_undo:
                clicked.pop()
        elif res == Rhino.Input.GetResult.Nothing:
            return "ok", clicked, opt_r.CurrentValue, opt_w.CurrentValue
        else:
            return None


def ask_build_anyway():
    go = Rhino.Input.Custom.GetOption()
    go.SetCommandPrompt("直管部が足りない所があります。どうしますか（Esc でやめる）")
    i_make = go.AddOption("このまま作る")
    i_fix = go.AddOption("角を直す")
    if go.Get() != Rhino.Input.GetResult.Option:
        return None
    return "make" if go.Option().Index == i_make else ("fix" if go.Option().Index == i_fix else None)


def weld_port_row(ids, port):
    """溶接継手の口なら、その口の太さの表の行（材質・呼び厚さ・呼び径・外径・厚さ・F）を返す。
    そうでなければ None。レジューサは口ごとに太さが違うので、口の端面のいちばん大きい丸から外径を読む"""
    oid = next((i for i in ids if rs.GetUserText(i, "分類") == wf.CATEGORY), None)
    if oid is None:
        return None
    material = rs.GetUserText(oid, "材質")
    sch = (rs.GetUserText(oid, "サイズ") or "").split(" ")[0]
    c, n = port
    r_max = 0.0
    for b in cp.breps_of([oid]):
        for e in b.Edges:
            ci = cp.circle_of(e)
            if ci is None:
                continue
            v = ci[0] - c
            if abs(cp.dot(v, n)) < 0.01 and (v - n * cp.dot(v, n)).Length < 0.05:
                r_max = max(r_max, radius_of(e) or 0.0)
    for row in wf.load_table():
        if row["材質"] == material and row["呼び厚さ"] == sch and abs(row["外径"] - 2 * r_max) < 0.05:
            return row
    return None


def flange_port(ids, port):
    """フランジ（make_flange で作った物）の口なら dict を返す。そうでなければ None。
    {"形式", "呼び径", "口": (管が出る側の面の中心, 外向き), "厚さ": ガスケットが当たる面から管が出る側の面まで}
    BL は {"形式": "BL"} だけ。SOH はハブの側、SOP（表と裏が同じ形）はクリックした側から管を出す"""
    oid = next((i for i in ids if rs.GetUserText(i, "分類") == "フランジ"
                and (rs.GetUserText(i, "型番") or "").startswith("JIS B 2220 ")), None)
    if oid is None:
        return None
    kind = rs.GetUserText(oid, "型番").split(" ")[-1]
    if kind == "BL":
        return {"形式": "BL"}
    breps = cp.breps_of([oid])
    fls = cp.find_flanges(breps)
    if not fls:
        return None
    f = fls[0]
    n = f["n"]
    emin, emax = cp.axis_extent(breps, n)
    if emax > f["t1"] + 0.5:
        side = 1.0
    elif emin < f["t0"] - 0.5:
        side = -1.0
    else:
        side = 1.0 if cp.dot(port[1], n) > 0 else -1.0
    face = emax if side > 0 else emin
    gasket = f["t0"] if side > 0 else f["t1"]
    size = (rs.GetUserText(oid, "サイズ") or "").split(" ")[-1]
    return {"形式": kind, "呼び径": size[:-1] if size.endswith("A") else size,
            "口": (f["p"] + n * face, n * side), "厚さ": abs(face - gasket)}


def choose_pipe(size):
    """フランジ同士のとき、管の材質・呼び厚さを選んでもらう。戻り値は表の行。やめたら None"""
    rows = wf.load_table()
    last = sc.sticky.get("tube_route_flange_pipe", ("炭素鋼", "Sch40"))
    title = "フランジにつなぐ管"
    m = rs.ListBox(wf.MATERIALS, "{}A の管の材質を選んでください".format(size), title, last[0])
    if not m:
        return None
    schs = wf.schedules_for(rows, m, (size, None))
    if not schs:
        print("{}A の{}の管は表にありません（weld_fittings.csv）。".format(size, m))
        return None
    h = rs.ListBox(schs, "{}A の管の呼び厚さを選んでください".format(size), title, last[1] if last[1] in schs else None)
    if not h:
        return None
    sc.sticky["tube_route_flange_pipe"] = (m, h)
    return wf.find_row(rows, m, h, size)


def weld_pieces(vs, F):
    """中心線の頂点から、まっすぐな管 [(始点, 終点), ...] とエルボを置く面 [Plane, ...] を求める。
    エルボの面は、原点＝入る側の口、Z＝入ってくる向き、X＝出ていく向き（make_weld_fitting の向き）"""
    pipes, elbows = [], []
    cur = vs[0]
    for i in range(1, len(vs) - 1):
        a, b = cp.unit(vs[i] - vs[i - 1]), cp.unit(vs[i + 1] - vs[i])
        p1 = vs[i] - a * F
        if p1.DistanceTo(cur) > 0.01:
            pipes.append((cur, p1))
        elbows.append(Plane(p1, b, Vector3d.CrossProduct(a, b)))
        cur = vs[i] + b * F
    if vs[-1].DistanceTo(cur) > 0.01:
        pipes.append((cur, vs[-1]))
    return pipes, elbows


def create_weld_route(route, row):
    """管とエルボを図面に足す。戻り値は (管の本数, 管の長さの合計, エルボの個数)。作れなければ None"""
    pipes, elbows = weld_pieces(route["vertices"], row["F"])
    name = wf.size_text(row)
    shapes = []
    for p0, p1 in pipes:
        brep = make_tube(Rhino.Geometry.LineCurve(p0, p1), row["外径"], row["厚さ"])
        if brep is None:
            return None
        shapes.append((brep, p0.DistanceTo(p1)))
    for brep, length in shapes:
        oid = sc.doc.Objects.AddBrep(brep)
        rs.ObjectName(oid, "管 " + name)
        rs.SetUserText(oid, "分類", "管")
        rs.SetUserText(oid, "サイズ", name)
        rs.SetUserText(oid, "材質", row["材質"])
        rs.SetUserText(oid, "切断長さ(mm)", "{:.1f}".format(length))
    for pl in elbows:
        wf.add_fitting(wf.KINDS[0], row, None, pl)
    return len(shapes), sum(length for _, length in shapes), len(elbows)


def weld_route(s_ids, s_port, s_row, s_fl=None):
    """溶接継手・フランジの口から、角に 90°ロングエルボを置き、間をまっすぐな管でつなぐ。
    s_row: 始まりが溶接継手ならその表の行、s_fl: 始まりがフランジなら flange_port の値"""
    e = pick_port("終わりの溶接継手・フランジの口の近くをクリック（Enter で継手につながず点で終わる）", True)
    if e is None:
        return
    e_row = e_fl = None
    if e != "enter":
        e_ids, e_port = e
        if set(map(str, e_ids)) & set(map(str, s_ids)) and e_port[0].DistanceTo(s_port[0]) < 1e-6:
            print("始まりと同じ口が選ばれました。別の口を選んでください。")
            return
        e_row = weld_port_row(e_ids, e_port)
        e_fl = None if e_row else flange_port(e_ids, e_port)
        if e_fl and e_fl["形式"] == "BL":
            print("終わりのフランジは BL（ふた）なので、管をつなげません。別の口を選んでください。")
            return
        if e_row is None and e_fl is None:
            print("終わりの口は、溶接継手・フランジの口ではないようです。別の口を選んでください。")
            return
    row = s_row or e_row or choose_pipe(s_fl["呼び径"])
    if row is None:
        print("取り消しました。管は作っていません。")
        return
    name = "{} {}".format(row["材質"], wf.size_text(row))
    for label, r in (("始まり", s_row), ("終わり", e_row)):
        if r is not None and "{} {}".format(r["材質"], wf.size_text(r)) != name:
            print("始まり（{}）と終わり（{}）で、太さ・厚さ・材質が違います。".format(
                name, "{} {}".format(r["材質"], wf.size_text(r))))
            return
    for label, fl in (("始まり", s_fl), ("終わり", e_fl)):
        if fl is not None and fl["呼び径"] != row["呼び径"]:
            print("{}のフランジ（{}A）と管（{}A）で、呼び径が違います。".format(label, fl["呼び径"], row["呼び径"]))
            return
    fls = [fl for fl in (s_fl, e_fl) if fl]
    setback = 0.0
    if fls:
        setback = rs.GetReal("フランジのガスケットが当たる面から、管の端まで引っ込める長さ（mm）",
                             row["厚さ"], 0.0, min(fl["厚さ"] for fl in fls))
        if setback is None:
            print("取り消しました。管は作っていません。")
            return

    def spec(port, fl):  # (口の中心, 外向き, 差し込み深さ)
        if fl:
            return (fl["口"][0], fl["口"][1], fl["厚さ"] - setback)
        return (port[0], port[1], 0.0)
    start = spec(s_port, s_fl)
    end = spec(e_port, e_fl) if e != "enter" else None
    F = row["F"]
    print("管 {}：外径 {:g} mm・厚さ {:g} mm。角には 90°ロングエルボ（角から口まで {:g} mm）を置きます。".format(
        name, row["外径"], row["厚さ"], F))
    if fls:
        print("フランジには、ガスケットが当たる面から {:g} mm 手前まで管を差し込みます（切断長さに入ります）。".format(setback))
    hint = "直角に曲げる所。口の端面から {:g} mm 以上離す".format(F)

    clicked = []
    while True:
        got = pick_corners(start, end, clicked, F, 0.0, hint, options=False)
        if got is None:
            print("取り消しました。管は作っていません。")
            return
        clicked = got[1]
        route = plan_route(start, end, clicked, F, None, True)
        if not clicked and end is not None and route["errors"]:
            cands = auto_routes(start, end, F, None, True)
            if not cands:
                print("自動ではつなげませんでした。曲げる角の点をクリックしてください。")
                continue
            ans = choose_auto(cands, F, True)
            if ans is None:
                print("取り消しました。管は作っていません。")
                return
            kind, route = ans
            if kind == "edit":
                clicked = [Point3d(p) for p in route["vertices"][1:-1]]
                continue
        if not route["errors"]:
            for i, a in enumerate(route["angles"]):
                if abs(a - 90) > 0.01:
                    route["errors"].append("{}つ目の角が {:g}° です。エルボは 90° だけなので、直角にしてください。".format(
                        i + 1, round(a, 1)))
        for m in route["errors"]:
            print("作れません: " + m)
        if route["errors"]:
            continue
        made = create_weld_route(route, row)
        if made is None:
            print("管の形を作れませんでした。角の位置を変えてやり直してください。")
            continue
        sc.doc.Views.Redraw()
        print("完了: 管 {} を {} 本（長さの合計 {:.1f} mm）、90°ロングエルボを {} 個作りました。".format(
            name, made[0], made[1], made[2]))
        return


def make_thread_pipe(p0, axis, length, od, wall, d_thread, thread_len):
    """p0 から axis 向きに長さ length の管。両端 thread_len はねじの外径 d_thread の細い円柱（おねじ部）"""
    ro, ri, rt = od / 2, od / 2 - wall, d_thread / 2
    u = cp.perpendicular(axis)
    if 2 * thread_len >= length:
        prof = [(0, ri), (0, rt), (length, rt), (length, ri)]  # 全体がねじ部の短い管
    else:
        prof = [(0, ri), (0, rt), (thread_len, rt), (thread_len, ro), (length - thread_len, ro),
                (length - thread_len, rt), (length, rt), (length, ri)]
    pts = [p0 + axis * x + u * r for x, r in prof]
    pts.append(pts[0])
    rev = Rhino.Geometry.RevSurface.Create(Rhino.Geometry.PolylineCurve(pts), Line(p0, p0 + axis))
    brep = Rhino.Geometry.Brep.CreateFromRevSurface(rev, False, False) if rev else None
    if brep is None:
        return None
    brep.Faces.SplitKinkyFaces()
    return brep if brep.IsSolid else None


def thread_route(s_ids, s_port, size):
    """管用テーパめねじの口から、まっすぐ向かい合うめねじの口まで、両端おねじの SGP 管でつなぐ"""
    a_name, od, wall, a, f = THREAD_PIPES[size]
    e = pick_port("終わりの継手の、管用テーパめねじ（Rc{}）の口の近くをクリック".format(size), False)
    if not e or e == "enter":
        return
    e_ids, e_port = e
    if set(map(str, e_ids)) & set(map(str, s_ids)) and e_port[0].DistanceTo(s_port[0]) < 1e-6:
        print("始まりと同じ口が選ばれました。別の口を選んでください。")
        return
    e_th = cp.thread_of(e_ids, e_port)
    if e_th is None or e_th[0] != "めねじ":
        print("終わりの口は、管用テーパめねじではないようです。別の口を選んでください。")
        return
    if e_th[1] != size:
        print("始まり（Rc{}）と終わり（Rc{}）で、ねじの呼びが違います。".format(size, e_th[1]))
        return
    cs, ns = s_port
    ce, ne = e_port
    tol = max(sc.doc.ModelAbsoluteTolerance * 10, 0.01)
    t = cp.dot(ce - cs, ns)
    if cp.dot(ns, ne) > -0.9999 or (ce - cs - ns * t).Length > tol or t <= tol:
        print("2つの口がまっすぐ向かい合っていません。曲がる所は、先に connect_parts.py でねじ込みエルボなどを置いてから、"
              "向かい合う口どうしを選んでください。")
        return
    eng = cp.engage_length(size)
    length = t + 2 * eng
    thread_len = a + (f or 0.0)
    brep = make_thread_pipe(cs - ns * eng, cp.unit(ns), length, od, wall, cp.TAPER_THREADS[size][0], thread_len)
    if brep is None:
        print("管の形を作れませんでした。")
        return
    oid = sc.doc.Objects.AddBrep(brep)
    name = "SGP {}".format(a_name)
    rs.ObjectName(oid, "管 " + name)
    rs.SetUserText(oid, "分類", "管")
    rs.SetUserText(oid, "サイズ", "{} {}B(R{})".format(name, size, size))
    rs.SetUserText(oid, "材質", "炭素鋼")
    rs.SetUserText(oid, "切断長さ(mm)", "{:.1f}".format(length))
    rs.SetUserText(oid, "ねじ", "両端おねじ R{}".format(size))
    rs.SetUserText(oid, "ねじ部長さ(mm)", "{:g}".format(round(thread_len, 2)))
    sc.doc.Views.Redraw()
    print("完了: 管 {}（両端おねじ R{}）を作りました。切断長さ {:.1f} mm（両端を 基準の長さ a＝{:g} mm ずつねじ込んだ長さ）、"
          "おねじ部 {:g} mm。".format(name, size, length, round(eng, 3), round(thread_len, 2)))
    if f is None:
        print("注意: R{} の有効ねじ部の長さは資料が見つからないので、おねじ部は基準の長さ a（{:g} mm）だけで描いています。".format(
            size, a))
    if 2 * thread_len >= length:
        print("注意: 管がおねじ部 2 つ分より短いので、全体をねじの太さで描きました。")


def choose_size():
    names = [row[0] for row in SIZES]
    return rs.ListBox(names, "口からチューブの太さを読み取れませんでした。チューブの太さを選んでください。", "チューブの太さ")


def tube_route():
    s = pick_port("始まりの継手の、チューブを差す口（または溶接継手・フランジの口・管用テーパめねじの口）の近くをクリック", False)
    if not s or s == "enter":
        return
    s_ids, s_port = s
    w_row = weld_port_row(s_ids, s_port)
    fl = None if w_row else flange_port(s_ids, s_port)
    if fl and fl["形式"] == "BL":
        print("このフランジは BL（ふた）なので、管をつなげません。")
        return
    if w_row is not None or fl is not None:
        weld_route(s_ids, s_port, w_row, fl)
        return
    th = cp.thread_of(s_ids, s_port)
    if th is not None and th[0] == "めねじ":
        thread_route(s_ids, s_port, th[1])
        return
    s_info = tube_port(cp.breps_of(s_ids), s_port)
    if s_info is None:
        size = choose_size()
        if not size:
            return
        s_info = (size, size_row(size)[2])
        print("差し込み深さはカタログの値 {:g} mm を使います。".format(s_info[1]))
    size = s_info[0]
    _, od, d_cat, L, r_list = size_row(size)

    e = pick_port("終わりの継手の、チューブを差す口の近くをクリック（Enter で継手につながず点で終わる）", True)
    if e is None:
        return
    end = None
    if e != "enter":
        e_ids, e_port = e
        if set(map(str, e_ids)) & set(map(str, s_ids)) and e_port[0].DistanceTo(s_port[0]) < 1e-6:
            print("始まりと同じ口が選ばれました。別の口を選んでください。")
            return
        e_info = tube_port(cp.breps_of(e_ids), e_port)
        if e_info is None:
            print("終わりの口は、チューブを差す口ではないようです（ねじの口など）。別の口を選んでください。")
            return
        if e_info[0] != size:
            print("始まり（{}）と終わり（{}）でチューブの太さが違います。".format(size, e_info[0]))
            return
        end = (e_port[0], e_port[1], e_info[1])
    start = (s_port[0], s_port[1], s_info[1])

    for label, d in [("始まり", start[2])] + ([("終わり", end[2])] if end else []):
        if abs(d - d_cat) >= 0.2:
            print("注意: {}の継手の差し込み深さが、形からは {:g} mm、カタログでは {:g} mm です。形の値を使います。".format(
                label, round(d, 2), d_cat))

    wall = sc.sticky.get("tube_route_wall", 0.0)
    R = r_list[0] if r_list else None
    if R is None:
        R = rs.GetReal("{} の曲げR（mm）を入れてください（ベンダーの表にないサイズです）".format(size), od * 3, 0.1)
        if R is None:
            return
    msg = "チューブ {}：曲げR {:g} mm".format(size, round(R, 2))
    if len(r_list) > 1:
        msg += "（{} mm も選べます。「曲げR」で変更）".format(" / ".join("{:g}".format(round(r, 2)) for r in r_list[1:]))
    msg += "、肉厚 {:g} mm（0 は中の詰まった棒）。".format(wall)
    if L is None:
        msg += " このサイズは最小直管部長さ L の表に無いので、点検しません。"
    print(msg)
    if L is not None:
        hint = "口の端面から {:.1f} mm 以上離す：90°曲げのとき".format(L - start[2] + R)
    else:
        hint = "始まりの口の軸の上"

    clicked = []
    while True:
        got = pick_corners(start, end, clicked, R, wall, hint)
        if got is None:
            print("取り消しました。チューブは作っていません。")
            return
        _, clicked, R, wall = got
        sc.sticky["tube_route_wall"] = wall
        route = plan_route(start, end, clicked, R, L)
        if not clicked and end is not None and route["errors"]:
            cands = auto_routes(start, end, R, L)
            if not cands:
                print("自動ではつなげませんでした。曲げる角の点をクリックしてください。")
                continue
            ans = choose_auto(cands, R)
            if ans is None:
                print("取り消しました。チューブは作っていません。")
                return
            kind, route = ans
            if kind == "edit":
                clicked = [Point3d(p) for p in route["vertices"][1:-1]]
                continue
        for m in route["errors"]:
            print("作れません: " + m)
        if route["errors"]:
            continue
        for m in route["warnings"]:
            print("注意: " + m)
        if route["warnings"]:
            ans = ask_build_anyway()
            if ans is None:
                print("取り消しました。チューブは作っていません。")
                return
            if ans == "fix":
                continue
        oid, cut = create_tube(route, size, R, wall)
        if oid is None:
            print("チューブの形を作れませんでした。角の位置を変えてやり直してください。")
            continue
        sc.doc.Views.Redraw()
        bends = "、".join("{:g}°".format(round(a, 1)) for a in route["angles"])
        print("完了: チューブ {} を作りました。切断長さ {:.1f} mm、曲げ {} か所{}。".format(
            size, cut, len(route["angles"]), "（{}）".format(bends) if bends else ""))
        return


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("チューブ・管", tube_route)
