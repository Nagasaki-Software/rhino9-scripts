#! python3
# -*- coding: utf-8 -*-
"""溶接の配管を、工場で作る単位（スプール）に分けて、番号・アイソメの線画・CSV を作る

使い方:
  1. 実行すると「Enter でスプール図を作る」と出る
     現場で溶接するつなぎ目があれば、「現場溶接」を押して、その口の近くをクリック（もう一度クリックで外す）
  2. Enter で、スプールに分けて番号を入れ、図面の右側にスプールごとの線画を並べる（レイヤ「スプール図」）
  3. CSV の保存場所を聞かれる（キャンセルすると CSV だけ書かない）
スプールに入れるのは、溶接継手・溶接の管（ねじの無い管）・フランジ。バルブ・ねじ込み部品・チューブ・ボルトは入れない。
口でつながった部品は同じスプールにし、フランジの面で向かい合う所と、現場溶接の印の所で区切る。
番号は「ライン番号-S1」（ライン番号の無い部品は「S1」）。部品の情報「スプール番号」に入れる。
"""
import csv
import os
import sys

import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
from Rhino.Geometry import BoundingBox, Plane, Point3d, Transform, Vector3d

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import connect_parts as cp  # noqa: E402
import line_number as ln  # noqa: E402  部品とつなぎ目の見つけ方を共用する
import check_mismatch as cm  # noqa: E402  向かい合う口・部品の情報の読み方を共用する
import tube_route as tr  # noqa: E402  口のクリックを共用する

KEY = "スプール番号"
LAYER = "スプール図"
FIELD_LAYER = "現場溶接"
FIELD_TEXT = "現場溶接"
FIELD_NEAR = 30.0          # 印がこの距離（mm）以内にあるつなぎ目を現場溶接とみなす
VIEW_DIR = (1.0, -1.0, 1.0)  # 線画を見る向き（右手前の斜め上から）
GAP = 200.0                # 線画どうしの間（mm）
CSV_KEYS = ["分類", "型番", "サイズ", "材質", "切断長さ(mm)"]


def is_member(ids):
    """スプールに入れる部品か（溶接継手・溶接の管・フランジ）"""
    return cm.is_weld(ids) or cm.info(ids, "分類") == "フランジ"


def field_marks():
    if not rs.IsLayer(FIELD_LAYER):
        return []
    return [o for o in rs.ObjectsByLayer(FIELD_LAYER) or [] if rs.IsTextDot(o)]


def mark_near(pt):
    for o in field_marks():
        if rs.TextDotPoint(o).DistanceTo(pt) <= FIELD_NEAR:
            return o
    return None


def toggle_field_weld():
    """口をクリックして、現場溶接の印を付ける・外す。Enter で戻る"""
    while True:
        got = tr.pick_port("現場溶接にするつなぎ目の口の近くをクリック（もう一度クリックで外す。Enter で戻る）", True)
        if got is None or got == "enter":
            return
        pt = got[1][0]
        old = mark_near(pt)
        if old:
            rs.DeleteObject(old)
            print("現場溶接の印を外しました。")
        else:
            if not rs.IsLayer(FIELD_LAYER):
                rs.AddLayer(FIELD_LAYER, color=(0, 112, 192))
            rs.ObjectLayer(rs.AddTextDot(FIELD_TEXT, pt), FIELD_LAYER)
            print("現場溶接の印を付けました。")
        sc.doc.Views.Redraw()


def is_break(parts, i, p, j):
    """つなぎ目で区切るか：現場溶接の印、またはフランジの面で向かい合うつなぎ目
    （向かいのフランジ、そこに差した管の端、フランジに突き合わせた継手）。
    フランジに差した管は、口が同じ向き、またはフランジの面の後ろにあるので区切らない"""
    if mark_near(p[0]):
        return True
    q = cm.facing_port(parts[j][0], parts[j][1], p)
    if q is None or cp.dot(q[0] - p[0], p[1]) < -0.5:
        return False
    return bool(cp.flange_at_port(parts[i][1], p) or cp.flange_at_port(parts[j][1], q))


def find_spools(parts):
    """スプールの並び [(番号, [部品の番号, ...]), ...]"""
    members = [k for k, (ids, _) in enumerate(parts) if is_member(ids)]
    mset = set(members)
    root = {k: k for k in members}

    def top(k):
        while root[k] != k:
            root[k] = root[root[k]]
            k = root[k]
        return k

    for i, p, j in ln.joints(parts):
        if i in mset and j in mset and not is_break(parts, i, p, j):
            root[top(i)] = top(j)
    groups = {}
    for k in members:
        groups.setdefault(top(k), []).append(k)
    # ライン番号ごとに、左下手前から順に番号を付ける
    keyed = []
    for g in groups.values():
        lines = [cm.info(parts[k][0], ln.KEY) for k in g]
        named = [x for x in lines if x]
        line = max(set(named), key=named.count) if named else ""
        bb = ln.box_of([b for k in g for b in parts[k][1]])
        keyed.append(((line == "", line, round(bb.Min.X, 1), round(bb.Min.Y, 1), round(bb.Min.Z, 1)), line, sorted(g)))
    keyed.sort(key=lambda x: x[0])
    out, count = [], {}
    for _, line, g in keyed:
        count[line] = count.get(line, 0) + 1
        name = "{}-S{}".format(line, count[line]) if line else "S{}".format(count[line])
        out.append((name, g))
    return out


def set_numbers(parts, spools):
    """スプール番号を入れる。スプールに入らなくなった部品の古い番号は消す"""
    named = set()
    for name, g in spools:
        for k in g:
            for i in ln.geo_ids(parts[k][0]):
                rs.SetUserText(i, KEY, name)
            named.add(k)
    for k, (ids, _) in enumerate(parts):
        if k not in named:
            for i in ids:
                if rs.GetUserText(i, KEY):
                    rs.SetUserText(i, KEY)  # 値を渡さないと項目ごと消える


def iso_viewport():
    """斜め上から見る、平行投影の視点"""
    vp = Rhino.DocObjects.ViewportInfo()
    vp.ChangeToParallelProjection(True)
    d = Vector3d(*VIEW_DIR)
    vp.SetCameraLocation(Point3d(0, 0, 0) + d * 10000.0)
    vp.SetCameraDirection(-d)
    vp.SetCameraUp(Vector3d(0, 0, 1))
    return vp


def iso_curves(breps, vp):
    """隠れる線を消したアイソメの線（平らにしたもの）と、元の座標を線画の座標へ移す変換。作れなければ ([], None)。
    出てくる線は、すでに見る向きに合わせた座標（奥行きだけ残る）なので、平らにするだけでよい"""
    p = Rhino.Geometry.HiddenLineDrawingParameters()
    p.AbsoluteTolerance = sc.doc.ModelAbsoluteTolerance
    p.IncludeTangentEdges = False
    p.IncludeHiddenCurves = False
    p.SetViewport(vp)
    for b in breps:
        p.AddGeometry(b, Transform.Identity, None)
    hld = Rhino.Geometry.HiddenLineDrawing.Compute(p, True)
    if hld is None:
        return [], None
    flat = Transform.PlanarProjection(Plane.WorldXY)
    # 線画の座標は元の mm と縮尺が違うので、見る向きに直角な 1000 mm がいくつになるかを測って、mm に戻す
    w2h = flat * hld.WorldToHiddenLine
    side = Vector3d(1, 1, 0)  # VIEW_DIR に直角
    side.Unitize()
    a, b = w2h * Point3d(0, 0, 0), w2h * (Point3d(0, 0, 0) + side * 1000.0)
    fix = Transform.Scale(Point3d(0, 0, 0), 1000.0 / a.DistanceTo(b)) * flat
    out = []
    for seg in hld.Segments:
        if seg.SegmentVisibility != Rhino.Geometry.HiddenLineDrawingSegment.Visibility.Visible:
            continue
        c = seg.CurveGeometry.DuplicateCurve()
        c.Transform(fix)
        out.append(c)
    return out, fix * hld.WorldToHiddenLine


def clear_drawings():
    if rs.IsLayer(LAYER):
        rs.LayerVisible(LAYER, True)
        rs.LayerLocked(LAYER, False)
        old = rs.ObjectsByLayer(LAYER) or []
        if old:
            rs.DeleteObjects(old)
    else:
        rs.AddLayer(LAYER, color=(0, 0, 0))


def add_text(text, pt, h):
    """文字を、枠の高さがちょうど h になるように置く（図面の注記の倍率の設定に左右されないように、置いてから縮める）"""
    oid = rs.AddText(text, pt, h)
    bb = rs.BoundingBox(oid)
    tall = bb[3].Y - bb[0].Y if bb else 0.0
    if tall > 1e-6:
        rs.ScaleObject(oid, pt, (h / tall, h / tall, 1.0))
    return oid


def draw(parts, spools):
    """図面の右側に、スプールごとの線画・番号・管の切断長さを並べる。戻り値は作った線画の数"""
    model = ln.box_of([b for _, breps in parts for b in breps])
    x = model.Max.X + 500.0
    base_y = model.Min.Y
    vp = iso_viewport()
    made = 0
    for name, g in spools:
        breps = [b for k in g for b in parts[k][1]]
        crvs, flat = iso_curves(breps, vp)
        if not crvs:
            print("{} の線画を作れませんでした。".format(name))
            continue
        bb = BoundingBox.Empty
        for c in crvs:
            bb.Union(c.GetBoundingBox(True))
        move = Transform.Translation(x - bb.Min.X, base_y - bb.Min.Y, 0.0)
        h = max(10.0, bb.Diagonal.Length * 0.03)
        ids = []
        for c in crvs:
            c.Transform(move)
            ids.append(sc.doc.Objects.AddCurve(c))
        ids.append(add_text(name, Point3d(x, base_y + (bb.Max.Y - bb.Min.Y) + h, 0), h * 1.5))
        for k in g:
            pids = parts[k][0]
            cut = cm.info(pids, "切断長さ(mm)")
            if cm.info(pids, "分類") != "管" or not cut:
                continue
            c = move * (flat * ln.box_of(parts[k][1]).Center)
            ids.append(add_text("管 " + cut, c + Vector3d(h * 0.5, h * 0.5, 0), h))
        for i in ids:
            rs.ObjectLayer(i, LAYER)
        x += (bb.Max.X - bb.Min.X) + GAP
        made += 1
    return made


def csv_rows(parts, spools):
    """[(スプール番号, ライン番号, 分類, 型番, サイズ, 材質, 切断長さ, 個数), ...]"""
    rows = []
    for name, g in spools:
        counts = {}
        for k in g:
            ids = parts[k][0]
            key = (cm.info(ids, ln.KEY),) + tuple(cm.info(ids, c) for c in CSV_KEYS)
            counts[key] = counts.get(key, 0) + 1
        for key in sorted(counts, key=lambda t: (t[1], t[2], t[3], export_len(t[5]))):
            rows.append((name,) + key + (counts[key],))
    return rows


def export_len(text):
    try:
        return float(text)
    except ValueError:
        return 0.0


def write_csv(path, rows):
    with open(path, "w", encoding="utf-8-sig", newline="") as f:  # Excel で開いても文字化けしない形式
        w = csv.writer(f)
        w.writerow(["スプール番号", ln.KEY] + CSV_KEYS + ["個数"])
        for r in rows:
            w.writerow(list(r))


def ask_start():
    """Enter で True、Esc で False。「現場溶接」を押すと印を付けに行く"""
    while True:
        go = Rhino.Input.Custom.GetOption()
        go.SetCommandPrompt("Enter でスプール図を作る")
        go.AddOption("現場溶接")
        go.AcceptNothing(True)
        res = go.Get()
        if res == Rhino.Input.GetResult.Option:
            toggle_field_weld()
            continue
        return res == Rhino.Input.GetResult.Nothing


def make_spools():
    """スプールに分け、番号を入れて線画を並べる。戻り値は (部品の一覧, スプール, 線画の数)"""
    parts = ln.parts_in_doc()
    spools = find_spools(parts)
    set_numbers(parts, spools)
    rs.EnableRedraw(False)
    try:
        clear_drawings()
        made = draw(parts, spools) if spools else 0
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    return parts, spools, made


def spool():
    if not ask_start():
        print("やめました。何も変えていません。")
        return
    print("スプールに分けています...")
    parts, spools, made = make_spools()
    if not spools:
        print("スプールにする部品（溶接継手・溶接の管・フランジ）がありませんでした。")
        return
    print("スプール {} 個に番号を入れ、線画を {} 枚並べました（レイヤ「{}」）。".format(len(spools), made, LAYER))
    dialog = Rhino.UI.SaveFileDialog()
    dialog.Filter = "CSV Files (*.csv)|*.csv"
    dialog.Title = "スプールの部品一覧の保存"
    dialog.FileName = "Spools.csv"
    if not dialog.ShowDialog():
        print("完了: CSV は書き出していません。")
        return
    try:
        write_csv(dialog.FileName, csv_rows(parts, spools))
    except OSError as e:
        print("CSV を保存できませんでした。Excel で開いたままではありませんか？（{}）".format(e))
        return
    print("完了: CSV を保存しました: " + dialog.FileName)


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("スプール図", spool)
