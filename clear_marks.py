#! python3
# -*- coding: utf-8 -*-
"""確認で付けた札と印を全て消す（つなぎ忘れ・ぶつかり・食い違い・線から管・圧損・アイソメ図の札）

使い方: 実行するだけ。下のレイヤの物を全て消す。レイヤそのものは残す。
型番の札（_ModelNumbers）・スプール図・アイソメ図・現場溶接の札は消さない。
"""
import rhinoscriptsyntax as rs
import scriptcontext as sc

# check_open_ports.py・check_clash.py・check_mismatch.py・line_to_pipe.py・pressure_drop.py の LAYER、iso_drawing.py の TAG_LAYER と同じ名前
LAYERS = ("つなぎ忘れの口", "ぶつかり", "食い違い", "線から管", "圧損", "アイソメ図の札")


def clear_marks():
    counts = []
    rs.EnableRedraw(False)
    try:
        for name in LAYERS:
            if not rs.IsLayer(name):
                continue
            rs.LayerLocked(name, False)  # 鍵のかかった物・隠した物は消せないため、先に戻す
            old = rs.ObjectsByLayer(name) or []
            if old:
                rs.ShowObjects(old)
                rs.UnlockObjects(old)
                n = rs.DeleteObjects(old)
                counts.append("{} {} 個".format(name, n))
    finally:
        rs.EnableRedraw(True)
    sc.doc.Views.Redraw()
    if counts:
        print("完了: 札と印を消しました（{}）。".format("、".join(counts)))
    else:
        print("完了: 消す札はありませんでした。")


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("札を消す", clear_marks)
