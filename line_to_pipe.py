#! python3
# -*- coding: utf-8 -*-
"""描いておいた折れ線に沿って、溶接の管と 90°ロングエルボを作る

使い方:
  1. 直線だけの折れ線（直線1本でもよい）を描いておく
  2. 実行して、その線をクリック（先に選んでおいてもよい）
  3. 材質・呼び径・呼び厚さを選ぶ（前回選んだものが初めの値になる）
角ごとに 90°ロングエルボを置き、間をまっすぐな管でつなぐ。管の両端は線の両端の位置。
直角でない角や、エルボが入らないほど短い区間があるときは、何も作らずに札を付けて知らせる（レイヤ「線から管」）。
寸法は weld_fittings.csv、管とエルボの作り方は tube_route.py・make_weld_fitting.py と同じ。描いた線は残す。
"""
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402
import make_weld_fitting as wf  # noqa: E402  溶接継手の表と選び方を共用する
import tube_route as tr  # noqa: E402  管とエルボの作り方を共用する

LAYER = "線から管"
STICKY = "line_to_pipe_last"
ANGLE_TOL = 0.01  # 直角とみなす差（度）。tube_route.py と同じ


def polyline_points(crv):
    """直線だけの開いた線なら頂点の並び（重なった点・まっすぐ続く点は除く）。そうでなければ None"""
    ok, pl = crv.TryGetPolyline()
    if not ok or pl.IsClosed:
        return None
    pts = []
    for p in pl:
        if not pts or p.DistanceTo(pts[-1]) > 0.01:
            pts.append(Rhino.Geometry.Point3d(p))
    i = 1
    while i < len(pts) - 1:
        a, b = cp.unit(pts[i] - pts[i - 1]), cp.unit(pts[i + 1] - pts[i])
        if tr.bend_angle(a, b) < 1e-6:
            pts.pop(i)
        else:
            i += 1
    return pts if len(pts) >= 2 else None


def problems(pts, F):
    """作れない所 [(札の位置, 札の文字), ...]。直角でない角と、エルボが入らない短い区間"""
    out = []
    for i in range(1, len(pts) - 1):
        a, b = cp.unit(pts[i] - pts[i - 1]), cp.unit(pts[i + 1] - pts[i])
        ang = math.degrees(tr.bend_angle(a, b))
        if abs(ang - 90) > ANGLE_TOL:
            out.append((pts[i], "曲がり {:g}°（エルボは 90° だけ）".format(round(ang, 1))))
    last = len(pts) - 2
    for i in range(len(pts) - 1):
        # 区間の両端のうち、角の側にはエルボの F が要る
        need = F * ((1 if i > 0 else 0) + (1 if i < last else 0))
        length = pts[i].DistanceTo(pts[i + 1])
        if length < need - 0.01:
            mid = (pts[i] + pts[i + 1]) / 2.0
            out.append((mid, "短すぎ {:g} mm（{:g} mm 以上）".format(round(length, 1), round(need, 1))))
    return out


def choose(rows):
    """材質・呼び径・呼び厚さを選ぶ。戻り値は表の行。やめたら None"""
    last = sc.sticky.get(STICKY, ("炭素鋼", "50A", "Sch40"))
    title = "線から管を作る"
    m = rs.ListBox(wf.MATERIALS, "材質を選んでください", title, last[0])
    if not m:
        return None
    sizes = wf.sizes_for(rows, m, wf.KINDS[0])
    names = [s[0] for s in sizes]
    s = rs.ListBox(names, "呼び径を選んでください", title, last[1] if last[1] in names else None)
    if not s:
        return None
    pair = sizes[names.index(s)][1]
    schs = wf.schedules_for(rows, m, pair)
    h = rs.ListBox(schs, "呼び厚さを選んでください", title, last[2] if last[2] in schs else None)
    if not h:
        return None
    sc.sticky[STICKY] = (m, s, h)
    return wf.find_row(rows, m, h, pair[0])


def clear_dots():
    if rs.IsLayer(LAYER):
        rs.LayerVisible(LAYER, True)
        rs.LayerLocked(LAYER, False)
        old = rs.ObjectsByLayer(LAYER) or []
        if old:
            rs.DeleteObjects(old)
    else:
        rs.AddLayer(LAYER, color=(255, 0, 0))


def build(pts, row):
    """札を消し、作れない所があれば札を付けて None、なければ管とエルボを作って (本数, 長さの合計, エルボの数)"""
    clear_dots()
    bad = problems(pts, row["F"])
    for pt, text in bad:
        rs.ObjectLayer(rs.AddTextDot(text, pt), LAYER)
    if bad:
        return None, bad
    return tr.create_weld_route({"vertices": pts}, row), []


def line_to_pipe():
    oid = rs.GetObject("管にする折れ線をクリック", rs.filter.curve, preselect=True)
    if oid is None:
        return
    pts = polyline_points(rs.coercecurve(oid))
    if pts is None:
        print("直線だけでできた、開いた折れ線を選んでください（円弧・曲線・閉じた線は使えません）。")
        return
    row = choose(wf.load_table())
    if row is None:
        print("やめました。管は作っていません。")
        return
    name = "{} {}".format(row["材質"], wf.size_text(row))
    made, bad = build(pts, row)
    sc.doc.Views.Redraw()
    if bad:
        print("作れません: {} か所に札を付けました（レイヤ「{}」）。角は直角に、区間の長さは、角の側1つにつき "
              "エルボの {:g} mm 以上にしてください。管は作っていません。".format(len(bad), LAYER, row["F"]))
        return
    if made is None:
        print("管の形を作れませんでした。線の形を変えてやり直してください。")
        return
    print("完了: 管 {} を {} 本（長さの合計 {:.1f} mm）、90°ロングエルボを {} 個作りました。描いた線は残してあります。".format(
        name, made[0], made[1], made[2]))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("線から管", line_to_pipe)
