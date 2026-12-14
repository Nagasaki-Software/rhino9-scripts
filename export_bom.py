#! python3
# -*- coding: utf-8 -*-
"""図面内の全部品を「分類・サイズ・メーカ・型番」の組み合わせで数え、部品表CSVに書き出す。
チューブ・管（tube_route.py で作った物）は、材質と切断長さでも分けて数え、表の下に長さの合計を付ける"""
import csv

import Rhino
import rhinoscriptsyntax as rs

# 抽出するユーザーテキストのキー（CSVの列の順番もこの通り）
TARGET_KEYS = ["分類", "サイズ", "メーカ", "型番"]
# 右に足す列（今までの列の並びは変えない）。切断長さはチューブ・管にだけ入っている
EXTRA_KEYS = ["材質", "切断長さ(mm)"]
# いちばん右の列。line_number.py で入れる。ライン番号が違えば別の行で数える
LINE_KEY = "ライン番号"


def length_of(text):
    """切断長さの文字（例 "123.4"）を数にする。空や数でないときは 0"""
    try:
        return float(text)
    except ValueError:
        return 0.0


def bom_table(ids):
    """部品表の中身: (見出し, 行の一覧, 長さの合計の見出し, 長さの合計の行の一覧, 数えた物の数)。
    部品表 CSV（このファイル）と 3D PDF（export_3dpdf.py）で同じものを使う"""
    # 集計（キー：部品の情報の値のタプル、値：個数）
    part_counts = {}
    found_count = 0
    for obj_id in ids:
        values = []
        has_data = False  # 少なくとも1つデータが入っているか
        for key in TARGET_KEYS:
            val = rs.GetUserText(obj_id, key)
            if val is None:
                val = ""
            else:
                has_data = True
            values.append(val)

        # 一つでも情報があればリストに入れる
        if has_data:
            key_tuple = tuple(values + [rs.GetUserText(obj_id, k) or "" for k in EXTRA_KEYS + [LINE_KEY]])
            part_counts[key_tuple] = part_counts.get(key_tuple, 0) + 1
            found_count += 1

    # ライン番号→分類→型番→サイズ→メーカ→材質→切断長さの順に並べる。番号の無い部品は最後
    rows = sorted(part_counts.items(), key=lambda kv: (kv[0][6] == "", kv[0][6], kv[0][0], kv[0][3], kv[0][1],
                                                       kv[0][2], kv[0][4], length_of(kv[0][5])))
    # 長さの合計（分類・サイズ・材質ごと）：[本数, 合計長さ]
    totals = {}
    for values, count in rows:
        if values[5]:
            t = totals.setdefault((values[0], values[1], values[4]), [0, 0.0])
            t[0] += count
            t[1] += length_of(values[5]) * count
    head = TARGET_KEYS + ["Count"] + EXTRA_KEYS + ["合計長さ(mm)", LINE_KEY]
    body = []
    for values, count in rows:
        total = "{:.1f}".format(length_of(values[5]) * count) if values[5] else ""
        body.append(list(values[:4]) + [count] + list(values[4:6]) + [total, values[6]])
    thead = ["分類", "サイズ", "材質", "本数", "合計長さ(mm)", "合計長さ(m)"]
    tbody = [[kind, size, material, n, "{:.1f}".format(length), "{:.3f}".format(length / 1000.0)]
             for (kind, size, material), (n, length) in sorted(totals.items())]
    return head, body, thead, tbody, found_count


def doc_ids():
    """部品表に数える物：図面の物から、分解図のレイヤ（「分解図」とその下）の物を外す"""
    out = []
    for i in rs.AllObjects() or []:
        name = rs.ObjectLayer(i)
        if name == "分解図" or name.startswith("分解図::"):
            continue
        out.append(i)
    return out


def export_specific_bom():
    # 1. オブジェクトの収集
    print("スクリプトを開始します...")
    ids = doc_ids()
    if not ids:
        rs.MessageBox("オブジェクトが見つかりません。", 0, "エラー")
        return

    # 2. 集計
    print("集計中...")
    head, body, thead, tbody, found_count = bom_table(ids)
    print("集計完了: {0} 個のオブジェクトを集計しました。".format(found_count))

    # 3. 保存ダイアログ
    dialog = Rhino.UI.SaveFileDialog()
    dialog.Filter = "CSV Files (*.csv)|*.csv"
    dialog.Title = "パーツリスト保存"
    dialog.FileName = "PartsList_Spec.csv"
    if not dialog.ShowDialog():
        print("キャンセルされました。")
        return
    filepath = dialog.FileName

    # 4. CSV書き出し
    try:
        # utf-8-sig：Excel で開いても文字化けしない形式
        with open(filepath, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)  # 「,」や「"」を含む値も正しく囲む
            writer.writerow(head)
            writer.writerows(body)
            if tbody:
                writer.writerow([])
                writer.writerow(["長さの合計"])
                writer.writerow(thead)
                writer.writerows(tbody)
        rs.MessageBox("保存しました:\n" + filepath, 0, "完了")
    except OSError as e:
        rs.MessageBox("エラー: 保存できませんでした。\nExcelで開いたままではありませんか？", 0, "エラー")
        print(e)

if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("部品表", export_specific_bom)
