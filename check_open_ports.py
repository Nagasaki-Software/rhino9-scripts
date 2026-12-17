#! python3
# -*- coding: utf-8 -*-
"""図面の全部品の口を調べ、どこにもつながっていない口に赤い札（型番と口の大きさ）を付ける

使い方: 実行するだけ。札はレイヤ「つなぎ忘れの口」に置く。もう一度実行すると、前の札を消して置き直す。
つながっているかは、口の中心のそばにほかの部品・チューブ・管があるかで決める。
  そば ＝ 口の半径＋0.5 mm 以内（おねじの口はねじの外径の半径）。口の向きには 5 mm まで離れていてよい（フランジのガスケット分）
本物ではない口（ボールバルブのハンドルの根元や先、PE・PEG・PB16 の取付穴など）にも札が付く。
チューブ・管の先（継手につないでいない端）は調べない。
"""
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口を見つける処理を共用する

LAYER = "つなぎ忘れの口"
MARGIN = 0.5      # 口の半径に足す余裕（mm）
AXIAL_GAP = 5.0   # 口の向きに離れていてよい長さ（mm）
SKIP_KINDS = ("チューブ", "管")  # tube_route.py で作る物の分類
EXPLODE = "分解図"  # explode_view.py が写しを置くレイヤ（この下の子レイヤも含む）


def is_explode_layer(name):
    """分解図の写し・線画のレイヤか（部品として数えない）"""
    return name == EXPLODE or name.startswith(EXPLODE + "::")


def parts_in_doc():
    """図面の部品（グループはまとめて1つ）を [(ID一覧, Brep一覧), ...] で返す。札のレイヤの物は除く"""
    seen = set()
    parts = []
    for oid in rs.AllObjects() or []:
        if str(oid) in seen or rs.ObjectLayer(oid) == LAYER or is_explode_layer(rs.ObjectLayer(oid)):
            continue
        ids = [i for i in cp.part_ids(oid) if rs.ObjectLayer(i) != LAYER and not is_explode_layer(rs.ObjectLayer(i))]
        seen.update(str(i) for i in ids)
        breps = cp.breps_of(ids)
        if breps:
            parts.append((ids, breps))
    return parts


def label_of(ids):
    for key in ("型番", "分類"):
        for i in ids:
            v = rs.GetUserText(i, key)
            if v:
                return v
    return "（型番なし）"


def find_ports():
    """全部品の口を調べる。戻り値は [(ID一覧, 口, 札の文字, つながっているか), ...]"""
    parts = parts_in_doc()
    boxes = [[b.GetBoundingBox(True) for b in breps] for _, breps in parts]
    out = []
    for pi, (ids, breps) in enumerate(parts):
        # チューブ・管は、口につなぐ相手としてだけ使う（肉厚のあるチューブは端も口に見えるため）
        if any(rs.GetUserText(i, "分類") in SKIP_KINDS for i in ids):
            continue
        for port in cp.detect_ports(breps, cp.min_circles_for(ids), ids):
            c = port[0]
            th = cp.thread_of(ids, port)
            sec = cp.section_diameters(breps, port)
            if th and th[0] == "おねじ" and sec:
                r = sec[1] / 2.0
            else:
                r = sec[0] / 2.0 if sec else 0.0
            limit = math.hypot(r + MARGIN, AXIAL_GAP)
            joined = False
            for pj, (_, other) in enumerate(parts):
                if pj == pi:
                    continue
                for b, bb in zip(other, boxes[pj]):
                    if bb.ClosestPoint(c).DistanceTo(c) > limit:
                        continue
                    q = b.ClosestPoint(c)
                    v = q - c
                    axial = abs(cp.dot(v, port[1]))
                    if axial <= AXIAL_GAP and cp.planar_dist(c, q, port[1]) <= r + MARGIN:
                        joined = True
                        break
                if joined:
                    break
            size = "{} {}".format(th[0], th[1]) if th else ("ø{:.1f}".format(sec[0]) if sec else "")
            out.append((ids, port, "{} {}".format(label_of(ids), size).strip(), joined))
    return out


def check_open_ports():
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
        ports = find_ports()
        open_ports = [p for p in ports if not p[3]]
        for _, port, text, _ in open_ports:
            dot = rs.AddTextDot(text, port[0])
            rs.ObjectLayer(dot, LAYER)
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    if open_ports:
        print("完了: 口 {} 個のうち、つながっていない口 {} 個に札を付けました（レイヤ「{}」）。"
              "ボールバルブのハンドルの穴や取付穴など、本物ではない口にも札が付きます。".format(len(ports), len(open_ports), LAYER))
    else:
        print("完了: 口 {} 個は、すべてつながっていました。".format(len(ports)))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("つなぎ忘れ", check_open_ports)
