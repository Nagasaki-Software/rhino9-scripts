#! python3
# -*- coding: utf-8 -*-
"""始まりと終わりの部品をクリックして、その間の流れ道の圧損（圧力損失）を計算する

使い方:
  1. 始まりの部品（流れの入口）をクリック
  2. 終わりの部品をクリック（Enter で始まりの部品だけ）
  3. 流体・温度・入口の圧力・流量と単位を入れる
  4. 結果を見て、部品ごとの内訳を CSV に保存する
道筋の見つけ方は line_number.py と同じ（口でつながった部品をたどって、間の部品がいちばん少ないもの）。
分岐（チーズ・ティーなど）は、全量が道筋を流れるとして計算し、札を付ける（レイヤ「圧損」）。
チューブの肉厚は 1 mm（細いチューブは外径の 2 割）、管の肉厚は weld_fittings.csv の厚さ。
メーカーの継手は口の向きから一般的なねじ込み継手の値で代わりに計算するので、目安の値になる。
fluids と CoolProp が要る。入っていなければ setup_packages.py を先に動かす。
"""
import csv
import math
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402  口を見つける処理を共用する
import line_number as ln  # noqa: E402  道筋の見つけ方を共用する
import make_weld_fitting as wf  # noqa: E402  溶接継手と管の寸法の表
import tube_route as tr  # noqa: E402  チューブの外径の表

TITLE = "圧損"
LAYER = "圧損"
STICKY = "pressure_drop_last"
FITTING_PREFIXES = ("チューブ継手", "ねじ込み継手")
SILENT_KINDS = ("フランジ", "ガスケット", "六角ボルト", "六角ナット")  # 計算に入れないが、札も付けない
BRANCH_TAG = "分岐：全量が流れるとして計算"
NO_ID_TAG = "内径が分からない"
CANT_PROPS = ("この温度・圧力では「{}」の性質を出せません（凍る温度より低い、途中で液や固体になる など）。\n"
              "温度・圧力を直してください。くわしい理由はコマンド欄に出ています。")
KEYS = ("分類", "型番", "サイズ", "材質", "切断長さ(mm)", "曲げ角度(度)", "曲げR(mm)", "ライン番号")
COLS = ("順番", "分類", "型番", "サイズ", "内径(mm)", "長さ(mm)", "K", "流速(m/s)", "レイノルズ数", "圧損(kPa)",
        "出口の圧力(MPa)", "メモ")


def adjacency(parts, jts):
    """line_number.connections と同じ。joints を 2 回調べないよう、渡された jts から作る"""
    adj = [set() for _ in parts]
    for i, _, j in jts:
        adj[i].add(j)
        adj[j].add(i)
    return adj


def info_of(ids):
    """部品（グループ）の中で、最初に見つかった値を使う"""
    info = {}
    for key in KEYS:
        info[key] = next((v for v in (rs.GetUserText(i, key) for i in ids) if v), "")
    return info


def port_toward(jts, i, j):
    """部品 i の口のうち、部品 j のほうを向いた口。無ければ None"""
    return next((port for a, port, b in jts if a == i and b == j), None)


def angle_of(p, q):
    """2 つの口の外向きの向きのなす角（度）"""
    c = max(-1.0, min(1.0, cp.dot(cp.unit(p[1]), cp.unit(q[1]))))
    return math.degrees(math.acos(c))


def label_of(info):
    return info["分類"] or info["型番"] or "名前なし"


def pipe_element(info, table, pc):
    sz = pc.parse_pipe_size(info["サイズ"])
    row = sz and wf.find_row(table, info["材質"] or "炭素鋼", sz[0], sz[1])
    try:
        length = float(info["切断長さ(mm)"]) / 1000.0
    except ValueError:
        length = None
    if not row or length is None:
        return None
    import fluids
    rough = pc.ROUGH_STAINLESS if info["材質"] == "ステンレス" else fluids.material_roughness("Carbon steel, bare")
    return {"kind": "pipe", "d": (row["外径"] - 2 * row["厚さ"]) / 1000.0, "L": length, "rough": rough}


def tube_element(info, pc):
    row = tr.size_row(info["サイズ"])
    try:
        length = float(info["切断長さ(mm)"]) / 1000.0
    except ValueError:
        length = None
    if not row or length is None:
        return None
    bends = [(a, r / 1000.0) for a, r in pc.parse_bends(info["曲げ角度(度)"], info["曲げR(mm)"])]
    return {"kind": "tube", "d": pc.tube_id(row[1]) / 1000.0, "L": length, "rough": pc.ROUGH_STAINLESS, "bends": bends}


def weld_element(info, table, shape, pc):
    sz = pc.parse_pipe_size(info["サイズ"])
    mat = info["材質"] or "炭素鋼"
    big = sz and wf.find_row(table, mat, sz[0], sz[1])
    if not big:
        return None
    d = (big["外径"] - 2 * big["厚さ"]) / 1000.0
    small = sz[2] and wf.find_row(table, mat, sz[0], sz[2])
    ds = (small["外径"] - 2 * small["厚さ"]) / 1000.0 if small else None
    model = info["型番"]
    if "エルボ" in model:
        return {"kind": "elbow_weld", "d": d}
    if "チーズ" in model:
        return {"kind": "tee_weld", "d": d, "d_branch": ds or d, "shape": shape}
    if "レジューサ" in model and ds:
        return {"kind": "reducer_weld", "d_big": d, "d_small": ds, "l": (big["H"] / 1000.0) if big["H"] else None}
    return None


def analyze(parts, path, jts, table):
    """道筋の部品から、計算の要素・部品の情報・札を作る"""
    import pressure_calc as pc
    elems, infos, tags = [], [], []
    for n, i in enumerate(path):
        ids, breps = parts[i]
        info = info_of(ids)
        kind = info["分類"]
        p_in = port_toward(jts, i, path[n - 1]) if n > 0 else None
        p_out = port_toward(jts, i, path[n + 1]) if n + 1 < len(path) else None
        shape = pc.shape_of(angle_of(p_in, p_out)) if p_in and p_out else "straight"
        if kind == "管":
            e = pipe_element(info, table, pc)
        elif kind == "チューブ":
            e = tube_element(info, pc)
        elif kind == "溶接継手":
            e = weld_element(info, table, shape, pc)
        elif kind.startswith(FITTING_PREFIXES):
            e = {"kind": "fitting", "shape": shape}
            if shape == "other":
                tags.append((n, "計算に入れていない：" + label_of(info)))
        elif kind in SILENT_KINDS:
            e = {"kind": "none"}
        else:
            e = {"kind": "none"}
            tags.append((n, "計算に入れていない：" + label_of(info)))
        if e is None:
            e = {"kind": "none"}
            tags.append((n, NO_ID_TAG))
        if kind not in ("管", "チューブ") and len(cp.detect_ports(breps, cp.min_circles_for(ids), ids)) >= 3:
            tags.append((n, BRANCH_TAG))
        elems.append(e)
        infos.append(info)
    return elems, infos, tags


def part_center(parts, k):
    bb = Rhino.Geometry.BoundingBox.Empty
    for b in parts[k][1]:
        bb = Rhino.Geometry.BoundingBox.Union(bb, b.GetBoundingBox(True))
    return bb.Center


def part_z(parts, k):
    return part_center(parts, k).Z


def put_tags(parts, path, tags):
    """前の札を消してから、部品の真ん中に札を付ける。付けた数を返す"""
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
        for n, text in tags:
            dot = rs.AddTextDot(text, part_center(parts, path[n]))
            rs.ObjectLayer(dot, LAYER)
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    return len(tags)


def csv_rows(infos, elems, rows, stopped, notes):
    out = [list(COLS)]
    for n, (info, e) in enumerate(zip(infos, elems)):
        memo = "・".join(notes.get(n, []))
        if n < len(rows):
            r = rows[n]
            length = "{:.1f}".format(e["L"] * 1000) if "L" in e else ""
            out.append([n + 1, info["分類"], info["型番"], info["サイズ"], "{:.2f}".format(r["d"] * 1000), length,
                        "{:.3f}".format(r["K"]), "{:.3f}".format(r["V"]), "{:.0f}".format(r["Re"]),
                        "{:.3f}".format(r["dP"] / 1000), "{:.4f}".format((r["P_out"] - 101325.0) / 1e6),
                        memo + ("・ここで止めた" if n == stopped else "")])
        else:
            out.append([n + 1, info["分類"], info["型番"], info["サイズ"], "", "", "", "", "", "", "",
                        "計算していない（途中で止めた）"])
    total = sum(r["dP"] for r in rows)
    out.append(["合計", "", "", "", "", "", "", "", "", "{:.3f}".format(total / 1000), "", ""])
    return out


def write_csv(path, infos, elems, rows, stopped, footer, notes=None):
    """部品ごとの内訳を書く（utf-8-sig）。Excel で開いたままなら、閉じてもらって書き直す"""
    table = csv_rows(infos, elems, rows, stopped, notes or {})
    table.append([])
    table.extend([list(x) for x in footer])
    while True:
        try:
            with open(path, "w", encoding="utf-8-sig", newline="") as f:
                csv.writer(f).writerows(table)
            return True
        except PermissionError:
            if rs.MessageBox("{} に書き込めません。Excel で開いたままなら、Excel を閉じてから OK を押してください。".format(
                    os.path.basename(path)), 1 | 48, TITLE) != 1:
                return False


def ask_conditions():
    """流体・温度・入口の圧力・流量と単位を聞く。前回の値を初めの値にする。やめたら None"""
    import pressure_calc as pc
    from CoolProp.CoolProp import PropsSI
    last = sc.sticky.get(STICKY, {"流体": "水", "その他": "", "温度": "20", "圧力": "0.3", "流量": "10",
                                  "単位": {"液体": "L/min", "気体": "NL/min"}})
    names = [n for n, _ in pc.FLUIDS] + ["その他"]
    fluid = rs.ListBox(names, "流体を選んでください", TITLE, last["流体"])
    if fluid is None:
        return None
    if fluid == "その他":
        while True:
            name = rs.StringBox("CoolProp の流体の名前を入れてください（例 Argon、CarbonDioxide）", last["その他"], TITLE)
            if not name:
                return None
            try:
                PropsSI("D", "T", 293.15, "P", pc.P_ATM, name)
                break
            except ValueError:
                rs.MessageBox("「{}」は CoolProp の流体の名前にありません。".format(name), 48, TITLE)
        last["その他"] = name
    else:
        name = dict(pc.FLUIDS)[fluid]
    # rs.PropertyListBox はインターネットに接続できないパソコンの Rhino で落ちた（coreclr.dll）ので、コマンド欄で 1 つずつ聞く
    asks = [("温度（℃）", "温度", lambda v: v > -273.15, "温度は -273.15 より上"),
            ("入口の圧力（MPa、ゲージ圧）", "圧力", lambda v: v > -0.1, "圧力は -0.1 より上"),
            ("流量（単位は次に選ぶ）", "流量", lambda v: v > 0, "流量は 0 より大きい")]
    while True:
        got = []
        for prompt, key, ok, rule in asks:
            try:
                default = float(last[key])
            except ValueError:
                default = None
            while True:
                v = rs.GetReal(prompt, default)
                if v is None:
                    return None
                if ok(v):
                    break
                rs.MessageBox("{}の数字で入れてください。".format(rule), 48, TITLE)
            got.append("{:g}".format(v))
            last[key] = got[-1]
        T, P, Q = (float(x) for x in got)
        try:
            gas = pc.is_gas(name, T + 273.15, P * 1e6 + pc.P_ATM)
            break
        except ValueError as ex:
            print("CoolProp: {}".format(ex))
            rs.MessageBox(CANT_PROPS.format(fluid if fluid != "その他" else name), 48, TITLE)
    group = "気体" if gas else "液体"
    units = pc.units_for(gas)
    unit = rs.ListBox(units, "流量の単位を選んでください（{}）".format(group), TITLE,
                      last["単位"][group] if last["単位"][group] in units else units[0])
    if unit is None:
        return None
    last.update({"流体": fluid, "温度": got[0], "圧力": got[1], "流量": got[2]})
    last["単位"][group] = unit
    sc.sticky[STICKY] = last
    return {"流体": fluid if fluid != "その他" else name, "name": name, "温度": T, "圧力": P, "流量": Q, "単位": unit}


def run_calc(parts, path, jts, table, cond):
    """計算して、画面と CSV に出す材料をまとめる"""
    import pressure_calc as pc
    elems, infos, tags = analyze(parts, path, jts, table)
    if not pc.fill_diameters(elems):
        return {"error": "道筋の部品の内径が 1 つも分かりませんでした。管・チューブの「サイズ」と「切断長さ(mm)」を確かめてください。",
                "tags": tags}
    T = cond["温度"] + 273.15
    P_in = cond["圧力"] * 1e6 + pc.P_ATM
    dz = (part_z(parts, path[-1]) - part_z(parts, path[0])) / 1000.0
    try:
        mdot = pc.mass_flow(cond["name"], cond["流量"], cond["単位"], T, P_in)
        rows, stopped = pc.solve(elems, cond["name"], T, P_in, mdot)
        dp_height = pc.height_dp(cond["name"], T, P_in, dz)
    except ValueError as ex:
        print("CoolProp: {}".format(ex))
        return {"error": CANT_PROPS.format(cond["流体"]), "tags": tags}
    return {"elems": elems, "infos": infos, "tags": tags, "rows": rows, "stopped": stopped,
            "total": sum(r["dP"] for r in rows), "P_out": rows[-1]["P_out"] - pc.P_ATM,
            "fastest": max(range(len(rows)), key=lambda n: rows[n]["V"]),
            "dz": dz, "dp_height": dp_height}


def pressure_drop():
    try:
        import pressure_calc  # noqa: F401  fluids と CoolProp が入っているかを先に確かめる
    except ImportError:
        rs.MessageBox("圧損の計算に使う部品（fluids・CoolProp）が入っていません。\n"
                      "setup_packages.py を Rhino のスクリプトエディタで開いて、1 回動かしてください。", 48, TITLE)
        return
    a = ln.pick("始まりの部品（流れの入口）をクリック", False)
    if a is None or a == "enter":
        return
    b = ln.pick("終わりの部品をクリック（Enter で始まりの部品だけ）", True)
    if b is None:
        return
    print("つながりを調べています...")
    parts = ln.parts_in_doc()
    start = ln.part_index(parts, a)
    end = start if b == "enter" else ln.part_index(parts, b)
    if start is None or end is None:
        print("クリックした物を部品として見つけられませんでした。")
        return
    jts = ln.joints(parts)
    path = ln.shortest_path(adjacency(parts, jts), start, end)
    if path is None:
        print("始まりと終わりの部品がつながっていません。途中の部品の口がつながっているか、check_open_ports.py で確かめてください。")
        return
    rs.UnselectAllObjects()
    rs.SelectObjects([i for k in path for i in ln.geo_ids(parts[k][0])])
    sc.doc.Views.Redraw()
    try:
        cond = ask_conditions()
    finally:
        rs.UnselectAllObjects()
        sc.doc.Views.Redraw()
    if cond is None:
        print("やめました。札も CSV も作っていません。")
        return
    res = run_calc(parts, path, jts, wf.load_table(), cond)
    put_tags(parts, path, res["tags"])
    if "error" in res:
        rs.MessageBox(res["error"], 48, TITLE)
        return
    rows, infos = res["rows"], res["infos"]
    f = res["fastest"]
    lines = ["道筋の部品：{} 個".format(len(path)),
             "圧損の合計：{:.2f} kPa".format(res["total"] / 1000),
             "出口の圧力：{:.4f} MPa（ゲージ圧）".format(res["P_out"] / 1e6),
             "いちばん速い所：{:.2f} m/s（{}）".format(rows[f]["V"], label_of(infos[f])),
             "高さの差：{:+.2f} m → {:+.2f} kPa（上るとき＋。合計・出口の圧力には入れていない）".format(
                 res["dz"], res["dp_height"] / 1000)]
    if res["tags"]:
        lines.append("札：{} 個（レイヤ「{}」）".format(len(res["tags"]), LAYER))
    if res["stopped"] is not None:
        lines.insert(0, "圧損が大きすぎて、この計算では正しく出せません（{} 番目の部品で入口の圧力の半分を下回りました）。".format(
            res["stopped"] + 1))
    msg = "\n".join(lines)
    print("完了: " + msg.replace("\n", " / "))
    rs.MessageBox(msg, 64, TITLE)
    number = infos[0]["ライン番号"]
    folder = os.path.dirname(sc.doc.Path) if sc.doc.Path else None
    csv_path = rs.SaveFileName("部品ごとの内訳を CSV に保存", "CSV (*.csv)|*.csv||", folder,
                               "圧損_{}.csv".format(number) if number else "圧損.csv", "csv")
    if not csv_path:
        print("CSV は保存しませんでした。")
        return
    notes = {}
    for n, text in res["tags"]:
        notes.setdefault(n, []).append(text)
    footer = [("流体", cond["流体"]), ("温度(℃)", "{:g}".format(cond["温度"])),
              ("入口の圧力(MPa・ゲージ圧)", "{:g}".format(cond["圧力"])),
              ("流量", "{:g} {}".format(cond["流量"], cond["単位"])),
              ("高さの差(m)", "{:+.2f}".format(res["dz"])),
              ("高さの差による圧力の差(kPa)", "{:+.2f}（合計・出口の圧力には入れていない）".format(res["dp_height"] / 1000)),
              ("計算した日", __import__("datetime").date.today().isoformat())]
    if write_csv(csv_path, infos, res["elems"], rows, res["stopped"], footer, notes):
        print("CSV を保存しました: " + csv_path)


if __name__ == "__main__":
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("圧損", pressure_drop)
