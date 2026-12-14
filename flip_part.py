#! python3
# -*- coding: utf-8 -*-
"""置いてある部品の口2つを入れ替える（前後をひっくり返す）。口を結ぶ線のまわりに回すこともできる

使い方:
  1. 入れ替えたい口の近くをクリック
  2. 同じ部品の、もう1つの口の近くをクリック
  3. 「入れ替え」「回転90」「角度指定」で向きを変えて Enter（Esc で元に戻す）
入れ替え ＝ 2つの口の真ん中を中心に 180 度回す。口の位置が入れ替わるので、前後の部品とずれない。
  まっすぐ通る部品（バルブなど）は、ハンドルなど飛び出した部分の向きを変えずに前後だけ入れ替える。
  エルボ・チーズは、2つの口の向きのちょうど間を軸にして回す。
回転90・角度指定 ＝ 口を結ぶ線のまわりに回す。2つの口がまっすぐ向かい合う部品のときだけ出る。
グループの仲間と、型番の引出線も一緒に動く。ブロックで入っている部品（ボールバルブ）も回せる。
"""
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import Point3d, Transform, Vector3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口の見つけ方・クリックの扱い・引出線を共用する

SAME_POS = 0.1   # 入れ替えたあと、口の位置がこれ以上ずれたら知らせる（mm）
SAME_SIZE = 0.5  # 口の内径・外径がこれ以上違ったら知らせる（mm）


def is_straight(p1, p2):
    """2つの口がまっすぐ向かい合っているか（同じ線の上で、外向きが反対）"""
    (c1, n1), (c2, n2) = p1, p2
    return cp.dot(n1, n2) < -0.9999 and cp.planar_dist(c1, c2, n1) < 0.05


def swap_transform(ids, p1, p2):
    """口 p1 と p2 を入れ替える変換（2つの口の真ん中を中心に 180 度）"""
    (c1, n1), (c2, n2) = p1, p2
    mid = (c1 + c2) / 2.0
    if is_straight(p1, p2):
        # 飛び出した部分（部品の中心が管の線から外れている側）を軸にして回すと、その向きが変わらない
        d = cp.unit(c2 - c1)
        w = Point3d(*cp.part_center(ids)) - mid
        w = w - d * cp.dot(w, d)
        for ref in (Vector3d.ZAxis, Vector3d.XAxis):
            if w.Length >= 0.5:
                break
            w = ref - d * cp.dot(ref, d)  # 対称な部品：上下が変わらない向きで回す（縦の管なら X）
        axis = cp.unit(w)
    elif cp.dot(n1, n2) < -0.9999:
        # 向きは反対だが線がずれている：2つの口の軸が乗る面に垂直な軸
        axis = cp.unit(Vector3d.CrossProduct(n1, c2 - c1))
    else:
        axis = cp.unit(n1 + n2)  # エルボ・チーズ：2つの口の向きのちょうど間
    return Transform.Rotation(math.pi, axis, mid)


def check_swap(ids, p1, p2, xform):
    """入れ替えたときの注意の文。なければ空"""
    msgs = []
    c, n = Point3d(p1[0]), Vector3d(p1[1])
    c.Transform(xform)
    n.Transform(xform)
    off = c.DistanceTo(p2[0])
    if off > SAME_POS or cp.dot(n, p2[1]) < 0.9999:
        msgs.append("入れ替えても口の位置が {:g} mm ずれます（部品の形が対称ではありません）。".format(round(off, 1)))
    breps = cp.breps_of(ids)
    t1, t2 = cp.thread_of(ids, p1), cp.thread_of(ids, p2)
    s1, s2 = cp.section_diameters(breps, p1), cp.section_diameters(breps, p2)
    # 外径は比べない（断面にハンドルなど口と関係ない形も入るため）
    differ = t1 != t2 or bool(s1 and s2 and abs(s1[0] - s2[0]) > SAME_SIZE)
    if differ:
        msgs.append("2つの口の大きさが違うので、入れ替えると前後の部品と合わなくなります。")
    return msgs


def flip_part():
    first = cp.pick_part_port("入れ替えたい口の近くをクリック")
    if not first:
        return
    second = cp.pick_part_port("同じ部品の、もう1つの口の近くをクリック")
    if not second:
        return
    ids, p1 = first
    ids2, p2 = second
    if set(map(str, ids)) != set(map(str, ids2)):
        print("別の部品が選ばれました。同じ部品の口を2つクリックしてください。")
        return
    if p1[0].DistanceTo(p2[0]) < 0.01:
        print("同じ口が2回選ばれました。別の口をクリックしてください。")
        return

    targets = ids + cp.leaders_of(ids)
    straight = is_straight(p1, p2)
    swap = swap_transform(ids, p1, p2)
    axis = cp.unit(p2[0] - p1[0])
    total = Transform.Identity
    while True:
        go = Rhino.Input.Custom.GetOption()
        go.SetCommandPrompt("向きを変える（Enter で確定、Esc で元に戻す）")
        go.AcceptNothing(True)
        i_swap = go.AddOption("入れ替え")
        i_rot = go.AddOption("回転90") if straight else -99
        i_ang = go.AddOption("角度指定") if straight else -99
        res = go.Get()
        if res == Rhino.Input.GetResult.Nothing:
            print("完了: 部品の向きを変えました（{} 個の物を移動）。".format(len(targets))
                  if not total.IsIdentity else "向きは変えませんでした。")
            return
        if res != Rhino.Input.GetResult.Option:
            ok, inv = total.TryGetInverse()
            if ok:
                cp.apply(targets, inv)
            sc.doc.Views.Redraw()
            print("取り消しました。部品は元の向きに戻りました。")
            return
        idx = go.Option().Index
        if idx == i_swap:
            x = swap
            for m in check_swap(ids, p1, p2, swap):
                print(m)
        elif idx == i_rot:
            x = Transform.Rotation(math.radians(90.0), axis, p1[0])
        elif idx == i_ang:
            deg = rs.GetReal("口を結ぶ線のまわりに回す角度（度）", 180.0)
            if deg is None:
                continue
            x = Transform.Rotation(math.radians(deg), axis, p1[0])
        else:
            continue
        cp.apply(targets, x)
        total = x * total
        # 口の位置は変わらないので、次の入れ替えも同じ口どうしで計算し直す
        swap = x * swap * x.TryGetInverse()[1] if idx != i_swap else swap
        sc.doc.Views.Redraw()


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("前後入れ替え", flip_part)
