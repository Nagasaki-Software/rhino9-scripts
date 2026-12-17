#! python3
# -*- coding: utf-8 -*-
"""始まりと終わりの部品をクリックして、その間でつながっている部品に「ライン番号」を入れる

使い方:
  1. 始まりの部品をクリック
  2. 終わりの部品をクリック（Enter で始まりの部品だけ）
  3. 光った部品を確かめ、ライン番号を入れて Enter（Esc でやめる）
道筋は、口でつながった部品をたどって、間の部品がいちばん少ないもの。チューブ・管も入る。
道筋のフランジの間のボルト・ナット・ガスケット（flange_bolts.py で描いた組）にも同じ番号を入れる。
すでに別の番号が入っている部品は上書きしない（コマンド欄の「上書き」で切り替える）。
つながりの決め方は check_open_ports.py と同じ（口の中心のそばに相手の部品があるか）。
"""
import math
import os
import sys
from collections import deque

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口を見つける処理を共用する
import check_open_ports as cop  # noqa: E402  つながりの決め方を共用する

KEY = "ライン番号"
NOT_PARTS = (cop.LAYER, "ぶつかり", "食い違い")  # 札や印のレイヤ（部品として扱わない）
BOLT_KINDS = ("六角ボルト", "六角ナット", "ガスケット")
# 番号を入れる物の種類（面・ポリサーフェス・メッシュ・ブロック・押し出し）。札や引出線には入れない
GEO_TYPES = (8, 16, 32, 4096, 1073741824)
STICKY = "rhino9_line_number_last"


def parts_in_doc():
    """図面の部品（グループはまとめて1つ）を [(ID一覧, Brep一覧), ...] で返す"""
    seen = set()
    parts = []
    for oid in rs.AllObjects() or []:
        if str(oid) in seen or rs.ObjectLayer(oid) in NOT_PARTS or cop.is_explode_layer(rs.ObjectLayer(oid)):
            continue
        ids = [i for i in cp.part_ids(oid)
               if rs.ObjectLayer(i) not in NOT_PARTS and not cop.is_explode_layer(rs.ObjectLayer(i))]
        seen.update(str(i) for i in ids)
        breps = cp.breps_of(ids)
        if breps:
            parts.append((ids, breps))
    return parts


def joints(parts):
    """口でつながった所。[(部品 i, i の口, 部品 j), ...]（i の口のそばに部品 j がある）"""
    boxes = [[b.GetBoundingBox(True) for b in breps] for _, breps in parts]
    out = []
    for pi, (ids, breps) in enumerate(parts):
        # チューブ・管は口を調べず、継手の口の相手としてだけつながる（check_open_ports と同じ）
        if any(rs.GetUserText(i, "分類") in cop.SKIP_KINDS for i in ids):
            continue
        for port in cp.detect_ports(breps, cp.min_circles_for(ids), ids):
            c = port[0]
            th = cp.thread_of(ids, port)
            sec = cp.section_diameters(breps, port)
            if th and th[0] == "おねじ" and sec:
                r = sec[1] / 2.0
            else:
                r = sec[0] / 2.0 if sec else 0.0
            limit = math.hypot(r + cop.MARGIN, cop.AXIAL_GAP)
            for pj, other in enumerate(parts):
                if pj == pi:
                    continue
                for b, bb in zip(other[1], boxes[pj]):
                    if bb.ClosestPoint(c).DistanceTo(c) > limit:
                        continue
                    q = b.ClosestPoint(c)
                    if abs(cp.dot(q - c, port[1])) <= cop.AXIAL_GAP and cp.planar_dist(c, q, port[1]) <= r + cop.MARGIN:
                        out.append((pi, port, pj))
                        break
    return out


def connections(parts):
    """部品どうしのつながり。adj[i] は部品 i とつながっている部品の番号の集まり"""
    adj = [set() for _ in parts]
    for i, _, j in joints(parts):
        adj[i].add(j)
        adj[j].add(i)
    return adj


def shortest_path(adj, start, end):
    """start から end まで、間の部品がいちばん少ない道筋（部品の番号の並び）。つながっていなければ None"""
    prev = {start: None}
    todo = deque([start])
    while todo:
        i = todo.popleft()
        if i == end:
            path = []
            while i is not None:
                path.append(i)
                i = prev[i]
            return path[::-1]
        for j in sorted(adj[i]):
            if j not in prev:
                prev[j] = i
                todo.append(j)
    return None


def is_bolt_set(ids):
    kinds = [rs.GetUserText(i, "分類") for i in ids if rs.ObjectType(i) in GEO_TYPES]
    return bool(kinds) and all(k in BOLT_KINDS for k in kinds)


def box_of(breps, pad=0.0):
    bb = Rhino.Geometry.BoundingBox.Empty
    for b in breps:
        bb.Union(b.GetBoundingBox(True))
    bb.Inflate(pad)
    return bb


def touches(a, b):
    return (a.Min.X <= b.Max.X and b.Min.X <= a.Max.X and a.Min.Y <= b.Max.Y and b.Min.Y <= a.Max.Y
            and a.Min.Z <= b.Max.Z and b.Min.Z <= a.Max.Z)


def bolt_sets_between(parts, path):
    """道筋の部品2つ以上にかかっているボルト・ナット・ガスケットの組（2枚のフランジの間の組）"""
    on_path = set(path)
    path_boxes = [box_of(parts[i][1]) for i in path]
    out = []
    for k, (ids, breps) in enumerate(parts):
        if k in on_path or not is_bolt_set(ids):
            continue
        bb = box_of(breps, 1.0)
        if sum(1 for pb in path_boxes if touches(bb, pb)) >= 2:
            out.append(k)
    return out


def geo_ids(ids):
    return [i for i in ids if rs.ObjectType(i) in GEO_TYPES]


def part_index(parts, oid):
    for k, (ids, _) in enumerate(parts):
        if oid in ids:
            return k
    return None


def pick(prompt, allow_enter):
    """部品をクリックしてもらう。戻り値はクリックした物の ID、Enter なら "enter"、Esc なら None"""
    go = Rhino.Input.Custom.GetObject()
    go.SetCommandPrompt(prompt)
    go.GeometryFilter = (Rhino.DocObjects.ObjectType.Surface | Rhino.DocObjects.ObjectType.PolysrfFilter
                         | Rhino.DocObjects.ObjectType.Mesh | Rhino.DocObjects.ObjectType.InstanceReference
                         | Rhino.DocObjects.ObjectType.Extrusion)
    go.SubObjectSelect = False
    # 選ばれたままの物を答えにしない（始まりの部品が、そのまま終わりの部品にもなってしまうため）
    go.EnablePreSelect(False, True)
    go.AcceptNothing(allow_enter)
    res = go.Get()
    rs.UnselectAllObjects()
    if res == Rhino.Input.GetResult.Nothing:
        return "enter"
    if res != Rhino.Input.GetResult.Object:
        return None
    return go.Object(0).ObjectId


def ask_number():
    """ライン番号を聞く。戻り値は (番号, 上書きするか)。Esc なら (None, False)"""
    last = sc.sticky.get(STICKY, "")
    over = Rhino.Input.Custom.OptionToggle(False, "しない", "する")
    while True:
        gs = Rhino.Input.Custom.GetString()
        gs.SetCommandPrompt("ライン番号を入れて Enter")
        if last:  # Rhino が <前回の番号> と出し、Enter だけでその番号になる
            gs.SetDefaultString(last)
        gs.AddOptionToggle("上書き", over)
        gs.AcceptNothing(True)
        res = gs.Get()
        if res == Rhino.Input.GetResult.Option:
            continue
        if res == Rhino.Input.GetResult.String:
            text = gs.StringResult().strip()
        elif res == Rhino.Input.GetResult.Nothing:
            text = last
        else:
            return None, False
        if text:
            return text, over.CurrentValue
        print("ライン番号が空です。番号を入れてください。")


def apply_number(parts, members, number, overwrite):
    """members（部品の番号）に番号を入れる。戻り値は (入れた数, 別の番号で残した数)"""
    done = kept = 0
    for k in members:
        ids = geo_ids(parts[k][0])
        others = set(rs.GetUserText(i, KEY) or "" for i in ids) - {"", number}
        if others and not overwrite:
            kept += 1
            continue
        for i in ids:
            rs.SetUserText(i, KEY, number)
        done += 1
    return done, kept


def line_number():
    a = pick("始まりの部品をクリック", False)
    if a is None or a == "enter":
        return
    b = pick("終わりの部品をクリック（Enter で始まりの部品だけ）", True)
    if b is None:
        return
    print("つながりを調べています...")
    parts = parts_in_doc()
    start = part_index(parts, a)
    end = start if b == "enter" else part_index(parts, b)
    if start is None or end is None:
        print("クリックした物を部品として見つけられませんでした。")
        return
    path = shortest_path(connections(parts), start, end)
    if path is None:
        print("始まりと終わりの部品がつながっていません。途中の部品の口がつながっているか、check_open_ports.py で確かめてください。")
        return
    bolts = bolt_sets_between(parts, path)
    members = path + bolts
    sel = [i for k in members for i in geo_ids(parts[k][0])]
    rs.UnselectAllObjects()
    rs.SelectObjects(sel)
    sc.doc.Views.Redraw()
    try:
        number, overwrite = ask_number()
    finally:
        rs.UnselectAllObjects()
        sc.doc.Views.Redraw()
    if number is None:
        print("やめました。何も変えていません。")
        return
    sc.sticky[STICKY] = number
    done, kept = apply_number(parts, members, number, overwrite)
    msg = "完了: ライン番号「{}」を部品 {} 個に入れました（道筋 {} 個・ボルトの組 {} 組）。".format(
        number, done, len(path), len(bolts))
    if kept:
        msg += "別のライン番号が入っていた {} 個はそのまま残しました（変えるときは「上書き」を「する」に）。".format(kept)
    print(msg)


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("ライン番号", line_number)
