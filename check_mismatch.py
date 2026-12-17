#! python3
# -*- coding: utf-8 -*-
"""口でつながった部品どうしの食い違いを調べ、つなぎ目にオレンジの札を付ける

使い方: 実行するだけ。札はレイヤ「食い違い」に置く。もう一度実行すると、前の札を消して置き直す。
調べること（両側の情報がそろうときだけ。片側しか分からないつなぎ目は調べない）:
  ねじ     … 管用テーパねじの呼びが違う、おねじどうし・めねじどうし
  フランジ … ボルト穴の数・中心円の径・穴の径が違う
  溶接     … 溶接継手・溶接の管どうしで、外径・内径（厚さ）が違う
  材質     … 両方に材質が入っていて、違う
チューブと継手の太さ、材質の入っていない部品、ライン番号の違いは調べない。
つながりの決め方は check_open_ports.py・line_number.py と同じ。
"""
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口・ねじ・フランジを見つける処理を共用する
import line_number as ln  # noqa: E402  部品とつなぎ目の見つけ方を共用する

LAYER = "食い違い"
TOL = 0.5          # 径・中心円が同じとみなす差（mm）
FACE_GAP = 10.0    # 相手の口を探す、口の向きの距離（mm）。ねじ込み分・ガスケット分を含む
WELD_KIND = "溶接継手"  # make_weld_fitting.py の分類


def info(ids, key):
    for i in ids:
        v = rs.GetUserText(i, key)
        if v:
            return v
    return ""


def is_weld(ids):
    """溶接継手、または溶接の管（tube_route.py で作る、ねじの無い管）"""
    kind = info(ids, "分類")
    return kind == WELD_KIND or (kind == "管" and not info(ids, "ねじ"))


def facing_port(ids, breps, port):
    """port に向かい合う相手の口。無ければ None"""
    c, n = port
    for q in cp.detect_ports(breps, cp.min_circles_for(ids), ids):
        if cp.dot(q[1], n) < -0.99 and cp.planar_dist(c, q[0], n) < 1.0 and abs(cp.dot(q[0] - c, n)) <= FACE_GAP:
            return q
    return None


def thread_text(t):
    return ("R" if t[0] == "おねじ" else "Rc") + t[1]


def mismatches(a, p, b, q):
    """部品 a の口 p と、部品 b（向かい合う口 q、無ければ None）の食い違いを文の並びで返す"""
    a_ids, a_breps = a
    b_ids, b_breps = b
    out = []
    if q:
        ta, tb = cp.thread_of(a_ids, p), cp.thread_of(b_ids, q)
        if ta and tb:
            if ta[0] == tb[0]:
                out.append(ta[0] + "どうし")
            elif ta[1] != tb[1]:
                out.append("ねじの呼び違い {} × {}".format(thread_text(ta), thread_text(tb)))
        fa, fb = cp.flange_at_port(a_breps, p), cp.flange_at_port(b_breps, q)
        if fa and fb and (fa["count"] != fb["count"] or abs(fa["C"] - fb["C"]) > TOL or abs(fa["h"] - fb["h"]) > TOL):
            out.append("フランジ違い {}穴 C{:g} ø{:g} × {}穴 C{:g} ø{:g}".format(
                fa["count"], round(fa["C"], 1), round(fa["h"], 1), fb["count"], round(fb["C"], 1), round(fb["h"], 1)))
        if is_weld(a_ids) and is_weld(b_ids):
            sa, sb = cp.section_diameters(a_breps, p), cp.section_diameters(b_breps, q)
            if sa and sb:
                if abs(sa[1] - sb[1]) > TOL:
                    out.append("外径違い ø{:g} × ø{:g}".format(round(sa[1], 1), round(sb[1], 1)))
                elif abs(sa[0] - sb[0]) > TOL:
                    out.append("内径違い（厚さ違い） ø{:g} × ø{:g}".format(round(sa[0], 1), round(sb[0], 1)))
    ma, mb = info(a_ids, "材質"), info(b_ids, "材質")
    if ma and mb and ma != mb:
        out.append("材質違い {} × {}".format(ma, mb))
    return out


def find_mismatches():
    """戻り値は (調べたつなぎ目の数, [(札の位置, 札の文字), ...])"""
    parts = ln.parts_in_doc()
    seen = set()
    found = []
    for i, p, j in ln.joints(parts):
        key = frozenset((i, j))
        if key in seen:
            continue
        seen.add(key)
        q = facing_port(parts[j][0], parts[j][1], p)
        texts = mismatches(parts[i], p, parts[j], q)
        if texts:
            found.append((p[0], " / ".join(texts)))
    return len(seen), found


def check_mismatch():
    rs.EnableRedraw(False)
    try:
        if rs.IsLayer(LAYER):
            rs.LayerVisible(LAYER, True)
            rs.LayerLocked(LAYER, False)
            old = rs.ObjectsByLayer(LAYER) or []
            if old:
                rs.DeleteObjects(old)
        else:
            rs.AddLayer(LAYER, color=(255, 128, 0))
        count, found = find_mismatches()
        for pt, text in found:
            dot = rs.AddTextDot(text, pt)
            rs.ObjectLayer(dot, LAYER)
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    if found:
        print("完了: つなぎ目 {} か所のうち、食い違い {} か所に札を付けました（レイヤ「{}」）。".format(count, len(found), LAYER))
    else:
        print("完了: つなぎ目 {} か所に、食い違いはありませんでした。".format(count))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("食い違い", check_mismatch)
