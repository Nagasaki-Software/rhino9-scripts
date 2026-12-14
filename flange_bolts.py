#! python3
# -*- coding: utf-8 -*-
"""重ねた2枚のフランジに、ボルト・ナット・ガスケット（全面形）を描く

使い方:
  1. ボルトの頭を置く側のフランジをクリック
  2. 相手のフランジをクリック
  3. 表示されたボルトの太さ・長さを確かめて Enter（Esc で取り消し）
ボルト穴の位置・締める厚さ・すき間（ガスケットの厚さ）は形から測る。
ボルト・ナットは旧JIS（JIS B 1180 / B 1181 附属書JA、ナットは1種）の寸法で、ねじ山・座金は描かない。
ボルトの長さは「締める厚さ＋ナットの高さ＋ねじ山3つ分」を、長さの一覧（在庫のある長さ）に切り上げる。
すき間が 0 ならガスケットは描かない。
"""
import csv
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import Brep, Circle, Extrusion, LineCurve, Plane, Point3d, PolylineCurve, Transform, Vector3d

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import connect_parts as cp  # noqa: E402  フランジのボルト穴を見つける処理を共用する
import make_flange as mf  # noqa: E402  フランジの寸法表を共用する

BOLT_TABLE = os.path.join(HERE, "jis_bolt_b1180ja.csv")
GASKET_TABLE = os.path.join(HERE, "jis_gasket_b2404.csv")
MATCH_TOL = 0.5  # ボルト穴・中心円が「合っている」とみなす差（mm）


def load_bolts(path=BOLT_TABLE):
    out = {}
    with open(path, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            out[r["ねじ"]] = {
                "pitch": float(r["ピッチ"]), "s": float(r["ボルト頭の幅"]), "k": float(r["ボルト頭の高さ"]),
                "ns": float(r["ナットの幅"]), "m": float(r["ナットの高さ"]),
                "lengths": [int(x) for x in r["長さ一覧"].split()]}
    return out


def load_gaskets(path=GASKET_TABLE):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return {r["呼び径"]: float(r["内径"]) for r in csv.DictReader(f)}


def split_thread(name):
    """'M30×3' → ('M30', 3.0)、'M16' → ('M16', None)"""
    if "×" in name:
        a, b = name.split("×")
        return a, float(b)
    return name, None


def bolt_length(grip, nut_m, pitch, lengths):
    """(呼び長さ, 必要な長さ, 一覧に収まったか)"""
    need = grip + nut_m + 3 * pitch
    for L in lengths:
        if L >= need - 1e-6:
            return L, need, True
    return int(math.ceil(need / 10.0) * 10), need, False


def size_from_text(ids):
    """部品の情報「サイズ」（例 '10K 50A'）から (圧力, 呼び径)。無ければ None"""
    for oid in ids:
        s = rs.GetUserText(oid, "サイズ") or ""
        parts = s.split()
        if len(parts) == 2 and parts[0].endswith("K") and parts[1].endswith("A"):
            return parts[0], parts[1][:-1]
    return None


def outer_diameter(breps, fl, t_face):
    """フランジの軸と同じ軸にある、その面の丸い縁のうち一番大きい径"""
    best = 0.0
    axis_tol = max(cp.circle_tol() * 5, 0.05)
    for b in breps:
        for e in b.Edges:
            c = cp.circle_info(e)
            if c is None or abs(cp.dot(cp.unit(c[1]), fl["n"])) < 0.9999:
                continue
            v = c[0] - fl["p"]
            if (v - fl["n"] * cp.dot(v, fl["n"])).Length < axis_tol and abs(cp.dot(Vector3d(c[0]), fl["n"]) - t_face) < axis_tol:
                best = max(best, c[2] * 2)
    return best


def match_row(rows, D, C, n):
    """外径・中心円・本数がフランジの表と合う行（圧力・呼び径がひとつに決まるときだけ）"""
    found = set((r["圧力"], r["呼び径"]) for r in rows
                if abs(r["D"] - D) < MATCH_TOL and abs(r["C"] - C) < MATCH_TOL and r["ボルト本数"] == n)
    return found.pop() if len(found) == 1 else None


def pair_flanges(fa_list, fb_list):
    """2つの部品のフランジのうち、軸が同じでボルト穴が合い、向かい合う面がいちばん近い組。
    戻り値 (fa, fb, ta_face, tb_face, エラーの文) — t は fa の軸の向き(n)に沿った位置"""
    best, err = None, "2つの部品で、向かい合うフランジが見つかりませんでした。"
    for fa in fa_list:
        for fb in fb_list:
            n = fa["n"]
            if abs(cp.dot(n, fb["n"])) < 0.9999:
                continue
            off = fb["p"] - fa["p"]
            if (off - n * cp.dot(off, n)).Length > MATCH_TOL:
                continue
            if fa["count"] != fb["count"] or abs(fa["C"] - fb["C"]) > MATCH_TOL:
                err = "ボルト穴が合いません（こちら {} 本・φ{:g}、相手 {} 本・φ{:g}）。".format(
                    fa["count"], round(fa["C"], 1), fb["count"], round(fb["C"], 1))
                continue
            if not all(min(cp.planar_dist(h, g, n) for g in fb["holes"]) < MATCH_TOL for h in fa["holes"]):
                err = "ボルト穴の位置がずれています。connect_parts でつなぎ直してください。"
                continue
            sign = 1.0 if cp.dot(fb["n"], n) > 0 else -1.0
            fb_ts = sorted(t * sign for t in (fb["t0"], fb["t1"]))  # fb の面を fa の軸の向きで測る
            # fa の面のうち fb に近い方と、fb の面のうち fa に近い方
            if fb_ts[0] >= fa["t1"] - 1e-6:
                ta, tb, gap = fa["t1"], fb_ts[0], fb_ts[0] - fa["t1"]
            elif fb_ts[1] <= fa["t0"] + 1e-6:
                ta, tb, gap = fa["t0"], fb_ts[1], fa["t0"] - fb_ts[1]
            else:
                err = "2枚のフランジが重なって（食い込んで）います。"
                continue
            if best is None or gap < best[4]:
                best = (fa, fb, ta, tb, gap)
    if best is None:
        return None, None, None, None, err
    return best[0], best[1], best[2], best[3], None


def pick_flange(prompt):
    while True:
        oid = rs.GetObject(prompt, rs.filter.surface | rs.filter.polysurface | rs.filter.extrusion)
        if oid is None:
            return None
        ids = cp.part_ids(oid)
        breps = cp.breps_of(ids)
        fls = cp.find_flanges(breps)
        if fls:
            return ids, breps, fls
        print("この部品ではボルト穴の並び（フランジ）が見つかりませんでした。別の部品をクリックしてください。")


def plate(plane, outer, inners, height):
    """XY 面の外形 outer と穴 inners（閉じた曲線）を、plane の Z 向きに height だけ押し出した立体"""
    face = Brep.CreatePlanarBreps([outer] + list(inners), sc.doc.ModelAbsoluteTolerance)[0]
    solid = face.Faces[0].CreateExtrusion(LineCurve(Point3d(0, 0, 0), Point3d(0, 0, height)), True)
    if solid.SolidOrientation == Rhino.Geometry.BrepSolidOrientation.Inward:
        solid.Flip()
    solid.Transform(Transform.PlaneToPlane(Plane.WorldXY, plane))
    return solid


def hex_prism(plane, s, height, hole_d=None):
    """plane の原点を底面の中心に、plane の Z 向きに height の六角柱。X 軸の向きに平らな面を向ける"""
    r = s / math.sqrt(3.0)
    pts = [Point3d(r * math.cos(math.radians(30 + 60 * i)), r * math.sin(math.radians(30 + 60 * i)), 0) for i in range(7)]
    inners = [Circle(Plane.WorldXY, hole_d / 2.0).ToNurbsCurve()] if hole_d else []
    return plate(plane, PolylineCurve(pts), inners, height)


def disk(plane, od, height, id_=None, holes=(), hole_d=0.0):
    """plane の原点を底面の中心に、plane の Z 向きに height の円板（内径・穴つき）。holes は plane 上の (x, y)"""
    inners = [Circle(Plane.WorldXY, id_ / 2.0).ToNurbsCurve()] if id_ else []
    inners += [Circle(Plane(Point3d(x, y, 0), Vector3d.ZAxis), hole_d / 2.0).ToNurbsCurve() for x, y in holes]
    return plate(plane, Circle(Plane.WorldXY, od / 2.0).ToNurbsCurve(), inners, height)


def plan_bolts(a_ids, a_breps, fa_list, b_ids, b_breps, fb_list, bolts, gaskets, rows, ask=True):
    """描く内容を決める。戻り値は dict（エラーなら {"error": 文}）"""
    fa, fb, ta, tb, err = pair_flanges(fa_list, fb_list)
    if err:
        return {"error": err}
    n = fa["n"]
    u = n if tb >= ta else n * -1.0  # 頭側から相手側への向き
    sign = 1.0 if cp.dot(fb["n"], n) > 0 else -1.0
    # 締める範囲：fa の外側の面 〜 fb の外側の面（穴の両端）
    a_back = fa["t0"] if u is n or cp.dot(u, n) > 0 else fa["t1"]
    fb_ts = sorted(t * sign for t in (fb["t0"], fb["t1"]))
    b_back = fb_ts[1] if cp.dot(u, n) > 0 else fb_ts[0]
    grip = abs(b_back - a_back)
    gap = abs(tb - ta)
    # ねじの太さ：部品の情報 → 穴の径 → 選んでもらう
    info = size_from_text(a_ids) or size_from_text(b_ids)
    thread = None
    if info:
        r = next((x for x in rows if x["圧力"] == info[0] and x["呼び径"] == info[1]), None)
        thread = r["ねじ"] if r else None
    if thread is None:
        cands = set(split_thread(x["ねじ"])[0] for x in rows if abs(x["h"] - fa["h"]) < MATCH_TOL)
        if len(cands) == 1:
            thread = cands.pop()
    if thread is None:
        if not ask:
            return {"error": "穴の径 φ{:g} に合うねじが表にありません。".format(round(fa["h"], 1))}
        thread = rs.ListBox(sorted(bolts, key=lambda x: int(x[1:])),
                            "穴の径 φ{:g} に合うねじが表にありません。ねじを選んでください。".format(round(fa["h"], 1)),
                            "ボルトのねじ")
        if not thread:
            return {"error": "取り消しました。"}
    nominal, fine = split_thread(thread)
    if nominal not in bolts:
        return {"error": "ボルトの表に {} がありません。".format(nominal)}
    bt = bolts[nominal]
    pitch = fine or bt["pitch"]
    L, need, in_list = bolt_length(grip, bt["m"], pitch, bt["lengths"])
    plan = {"fa": fa, "fb": fb, "u": u, "n": n, "a_back": a_back, "b_back": b_back, "ta": ta, "tb": tb,
            "grip": grip, "gap": gap, "thread": thread, "nominal": nominal, "d": float(nominal[1:]),
            "bolt": bt, "L": L, "need": need, "in_list": in_list, "gasket": None}
    if gap > 0.01:
        od = min(outer_diameter(a_breps, fa, ta), outer_diameter(b_breps, fb, tb * sign)) or (fa["C"] + fa["h"] * 2)
        key = info or match_row(rows, od, fa["C"], fa["count"])
        gid, label, std = None, None, "JIS B 2404 全面形"
        if key and key[1] in gaskets:
            gid = gaskets[key[1]]
            label = "{} {}A t{:g}".format(key[0], key[1], round(gap, 2))
            if key[0] == "20K":
                std = "規格外（20K全面形）"
        elif ask:
            gid = rs.GetReal("ガスケットの内径（mm）。フランジの表と合わなかったので入力してください", fa["C"] - fa["h"] * 2, 1.0)
            if gid is None:
                return {"error": "取り消しました。"}
            label, std = "内径{:g} t{:g}".format(gid, round(gap, 2)), "全面形"
        else:
            return {"error": "ガスケットの内径が決まりません。"}
        plan["gasket"] = {"od": od, "id": gid, "label": label, "std": std}
    return plan


def draw(plan):
    """plan のとおりにボルト・ナット・ガスケットを足し、1つのグループにする。足した物の ID 一覧"""
    fa, u, n = plan["fa"], plan["u"], plan["n"]
    bt, d, L = plan["bolt"], plan["d"], plan["L"]
    axis_c = fa["p"]
    added = []

    def add(geo, kind, size, std):
        oid = sc.doc.Objects.Add(geo)
        rs.SetUserText(oid, "分類", kind)
        rs.SetUserText(oid, "サイズ", size)
        rs.SetUserText(oid, "型番", std)
        added.append(oid)

    for h in fa["holes"]:
        radial = h - axis_c
        radial = radial - n * cp.dot(radial, n)
        x = cp.unit(radial) if radial.Length > 1e-9 else cp.perpendicular(u)
        seat_a = h + n * plan["a_back"]
        seat_b = h + n * plan["b_back"]
        # 頭：座面から外へ k、軸：座面から相手側へ L
        head_pl = Plane(seat_a - u * bt["k"], x, Vector3d.CrossProduct(u, x))
        head = hex_prism(head_pl, bt["s"], bt["k"])
        shank = Extrusion.Create(Circle(Plane.WorldXY, d / 2.0).ToNurbsCurve(), L, True)
        shank.Transform(Transform.PlaneToPlane(Plane.WorldXY, Plane(seat_a, x, Vector3d.CrossProduct(u, x))))
        bolt = Brep.CreateBooleanUnion([head, shank.ToBrep()], sc.doc.ModelAbsoluteTolerance)
        bolt_geo = bolt[0] if bolt and len(bolt) == 1 else head
        add(bolt_geo, "六角ボルト", "{}×{}".format(plan["thread"], L), "JIS B 1180 附属書JA")
        nut = hex_prism(Plane(seat_b, x, Vector3d.CrossProduct(u, x)), bt["ns"], bt["m"], d)
        add(nut, "六角ナット", plan["thread"], "JIS B 1181 附属書JA 1種")
    g = plan["gasket"]
    if g:
        x0 = cp.perpendicular(u)
        pl = Plane(axis_c + n * plan["ta"], x0, Vector3d.CrossProduct(u, x0))
        holes = []
        for h in fa["holes"]:
            v = h - axis_c
            holes.append((cp.dot(v, pl.XAxis), cp.dot(v, pl.YAxis)))
        gk = disk(pl, g["od"], plan["gap"], g["id"], holes, fa["h"])
        add(gk, "ガスケット", g["label"], g["std"])
    grp = rs.AddGroup()
    rs.AddObjectsToGroup(added, grp)
    return added


def summary(plan):
    msg = "{}×{}・{} 本（締める厚さ {:g} mm、必要な長さ {:g} mm）".format(
        plan["thread"], plan["L"], plan["fa"]["count"], round(plan["grip"], 1), round(plan["need"], 1))
    if plan["gasket"]:
        msg += "、ガスケット {:g} mm".format(round(plan["gap"], 2))
    else:
        msg += "、ガスケットなし（すき間 0）"
    return msg


def flange_bolts():
    a = pick_flange("ボルトの頭を置く側のフランジをクリック")
    if not a:
        return
    b = pick_flange("相手のフランジをクリック")
    if not b:
        return
    if set(map(str, a[0])) & set(map(str, b[0])):
        print("同じ部品が選ばれました。別のフランジを選んでください。")
        return
    plan = plan_bolts(a[0], a[1], a[2], b[0], b[1], b[2], load_bolts(), load_gaskets(), mf.load_table())
    if "error" in plan:
        print(plan["error"])
        return
    if not plan["in_list"]:
        print("注意: 必要な長さ {:g} mm が長さの一覧を超えるため、{} mm にしました。".format(round(plan["need"], 1), plan["L"]))
    go = Rhino.Input.Custom.GetOption()
    go.SetCommandPrompt(summary(plan) + "（Enter で描く、Esc で取り消し）")
    go.AcceptNothing(True)
    if go.Get() != Rhino.Input.GetResult.Nothing:
        print("取り消しました。")
        return
    added = draw(plan)
    sc.doc.Views.Redraw()
    print("完了: " + summary(plan) + " を描きました（{} 個）。".format(len(added)))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("ボルト", flange_bolts)
