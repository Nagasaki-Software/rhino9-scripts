#! python3
# -*- coding: utf-8 -*-
"""図面の部品・チューブ・管どうしが重なっていないかを調べ、重なりを赤く描いて札（型番 × 型番）を付ける

使い方: 実行するだけ。重なりの形と札はレイヤ「ぶつかり」に置く。もう一度実行すると、前の物を消して置き直す。
つながっている口のまわりの重なり（ねじ込みの重なり、チューブの差し込み、突き合わせ）は数えない。
  つながっている ＝ check_open_ports.py と同じ判定（口の中心のそばに相手がある）
  口のまわり ＝ 口の外径の内側で、口の面から前後 40 mm まで
1 mm³ 未満の重なりは、面が触れているだけとみなして数えない。
閉じた立体でない形（ボールバルブ BSCSF32A の一部など）は、重なりの代わりに交わる線を赤く描く。
"""
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import Plane, Point3d, Transform

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402
import check_open_ports as cop  # noqa: E402  つながっているかの判定の値・札の型番を共用する

LAYER = "ぶつかり"
ZONE_DEPTH = 40.0   # つながった口の面から前後に、重なりを数えない長さ（mm）
MIN_VOLUME = 1.0    # これより小さい重なり（mm³）は数えない


def parts_in_doc():
    """図面の部品（グループはまとめて1つ）を [(ID一覧, Brep一覧), ...] で返す。札のレイヤの物は除く"""
    skip = (LAYER, cop.LAYER)
    seen = set()
    parts = []
    for oid in rs.AllObjects() or []:
        if str(oid) in seen or rs.ObjectLayer(oid) in skip or cop.is_explode_layer(rs.ObjectLayer(oid)):
            continue
        ids = [i for i in cp.part_ids(oid) if rs.ObjectLayer(i) not in skip and not cop.is_explode_layer(rs.ObjectLayer(i))]
        seen.update(str(i) for i in ids)
        breps = cp.breps_of(ids)
        if breps:
            parts.append((ids, breps))
    return parts


def union_box(boxes):
    bb = Rhino.Geometry.BoundingBox.Empty
    for b in boxes:
        bb.Union(b)
    return bb


def boxes_overlap(a, b):
    t = sc.doc.ModelAbsoluteTolerance
    return (a.Min.X <= b.Max.X + t and b.Min.X <= a.Max.X + t and a.Min.Y <= b.Max.Y + t and
            b.Min.Y <= a.Max.Y + t and a.Min.Z <= b.Max.Z + t and b.Min.Z <= a.Max.Z + t)


def port_zones(ids, breps):
    """部品の口ごとに (口, 判定の半径, 口のまわりの半径) を返す。チューブ・管は口を持たない扱い"""
    if any(rs.GetUserText(i, "分類") in cop.SKIP_KINDS for i in ids):
        return []
    out = []
    for port in cp.detect_ports(breps, cp.min_circles_for(ids), ids):
        th = cp.thread_of(ids, port)
        sec = cp.section_diameters(breps, port)
        if not sec:
            continue
        r = sec[1] / 2.0 if th and th[0] == "おねじ" else sec[0] / 2.0
        out.append((port, r, sec[1] / 2.0 + cop.MARGIN))
    return out


def touches(port, r, breps):
    """口の中心のそばに breps があるか（check_open_ports.py と同じ判定）"""
    c, n = port
    limit = math.hypot(r + cop.MARGIN, cop.AXIAL_GAP)
    for b in breps:
        if b.GetBoundingBox(True).ClosestPoint(c).DistanceTo(c) > limit:
            continue
        q = b.ClosestPoint(c)
        if abs(cp.dot(q - c, n)) <= cop.AXIAL_GAP and cp.planar_dist(c, q, n) <= r + cop.MARGIN:
            return True
    return False


def outside_zones(geoms, zones):
    """重なり（Brep か曲線）のうち、つながった口のまわりのものを除いた残りを返す。
    口のまわり ＝ 口の外径の内側・口の面から前後 ZONE_DEPTH 以内に入り、入った物をまとめた中心が口の軸に乗っている
    （ねじ山の輪や突き合わせの丸は軸が中心。ぴったりの穴に差したチューブは側面の直線も出るが、まとめれば軸が中心。
    部品どうしが横にずれて重なったものは中心が軸から外れる）"""
    rest = list(geoms)
    for (c, n), _, rz in zones:
        to_axis = Transform.PlaneToPlane(Plane(c, n), Plane.WorldXY)
        inside, union = [], Rhino.Geometry.BoundingBox.Empty
        for g in rest:
            bb = g.GetBoundingBox(to_axis)
            # 丸い重なりの箱の角は半径の √2 倍になるので、角ではなく辺までの距離で比べる
            r = max(abs(bb.Min.X), abs(bb.Max.X), abs(bb.Min.Y), abs(bb.Max.Y))
            if r <= rz and bb.Min.Z >= -ZONE_DEPTH and bb.Max.Z <= ZONE_DEPTH:
                inside.append(g)
                union.Union(bb)
        if inside and math.hypot(union.Center.X, union.Center.Y) <= cop.MARGIN:
            rest = [g for g in rest if not any(g is x for x in inside)]
    return rest


def overlap_of(a, b, tol):
    """a と b の重なり。([重なりのBrep], [交わる線]) を返す。閉じた立体どうしで計算できれば線は空"""
    if a.IsSolid and b.IsSolid:
        res = Rhino.Geometry.Brep.CreateBooleanIntersection(a, b, tol)
        if res is not None:
            pieces = []
            for p in res:
                mp = Rhino.Geometry.VolumeMassProperties.Compute(p)
                if mp and abs(mp.Volume) >= MIN_VOLUME:
                    pieces.append(p)
            return pieces, []
    ok, crvs, _ = Rhino.Geometry.Intersect.Intersection.BrepBrep(a, b, tol)
    return [], list(crvs or []) if ok else []


def find_clashes():
    """戻り値は [(札の文字, 札の位置, [重なりのBrep], [交わる線]), ...]"""
    tol = sc.doc.ModelAbsoluteTolerance
    parts = parts_in_doc()
    boxes = [[b.GetBoundingBox(True) for b in breps] for _, breps in parts]
    whole = [union_box(bx) for bx in boxes]
    zones = [port_zones(ids, breps) for ids, breps in parts]
    out = []
    for i in range(len(parts)):
        for j in range(i + 1, len(parts)):
            if not boxes_overlap(whole[i], whole[j]):
                continue
            # i と j がつながっている口だけを、重なりを数えない場所にする
            zs = [z for z in zones[i] if touches(z[0], z[1], parts[j][1])]
            zs += [z for z in zones[j] if touches(z[0], z[1], parts[i][1])]
            pieces, crvs = [], []
            for a, ba in zip(parts[i][1], boxes[i]):
                for b, bb in zip(parts[j][1], boxes[j]):
                    if not boxes_overlap(ba, bb):
                        continue
                    p, c = overlap_of(a, b, tol)
                    pieces += p
                    crvs += c
            pieces, crvs = outside_zones(pieces, zs), outside_zones(crvs, zs)
            if not pieces and not crvs:
                continue
            bb = union_box([g.GetBoundingBox(True) for g in pieces + crvs])
            text = "{} × {}".format(cop.label_of(parts[i][0]), cop.label_of(parts[j][0]))
            out.append((text, bb.Center, pieces, crvs))
    return out


def check_clash():
    rs.EnableRedraw(False)
    try:
        if rs.IsLayer(LAYER):
            rs.LayerVisible(LAYER, True)
            rs.LayerLocked(LAYER, False)
            old = rs.ObjectsByLayer(LAYER) or []
            if old:
                rs.DeleteObjects(old)
        else:
            rs.AddLayer(LAYER, color=(255, 0, 0))
        clashes = find_clashes()
        for text, pt, pieces, crvs in clashes:
            new = [sc.doc.Objects.AddBrep(p) for p in pieces] + [sc.doc.Objects.AddCurve(c) for c in crvs]
            new.append(rs.AddTextDot(text, pt))
            rs.ObjectLayer(new, LAYER)
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    if clashes:
        print("完了: ぶつかっている組が {} 組ありました。重なりを赤く描き、札を付けました（レイヤ「{}」）。"
              .format(len(clashes), LAYER))
    else:
        print("完了: ぶつかっている部品はありませんでした。")


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("ぶつかり", check_clash)
