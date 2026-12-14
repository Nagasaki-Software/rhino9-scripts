#! python3
# -*- coding: utf-8 -*-
"""フォルダ内（サブフォルダ含む）の STEP を、同じ場所に同じ名前の .3dm で一括保存する"""
import csv
import datetime
import os

import rhinoscriptsyntax as rs

# rs.MessageBox の戻り値
ANSWER_YES = 6
ANSWER_NO = 7


def batch_convert_step_to_3dm_recursive():
    # 1. フォルダを選択
    folder_path = rs.BrowseForFolder(message="STEPファイルが入っている親フォルダを選択してください（サブフォルダも検索します）")
    if not folder_path:
        return

    # 2. 変換対象リストの作成（サブフォルダも検索）
    print("ファイルを検索中...")
    target_files = []
    for root, dirs, files in os.walk(folder_path):
        for f in files:
            if f.lower().endswith((".stp", ".step")):
                target_files.append((root, f))

    if not target_files:
        print("指定フォルダおよびサブフォルダにSTEPファイルが見つかりません。")
        return

    # 同じ名前の .3dm が既にあるものの扱いを選んでもらう
    exist_count = sum(
        1 for root, f in target_files
        if os.path.exists(os.path.join(root, os.path.splitext(f)[0] + ".3dm"))
    )
    overwrite = False
    if exist_count:
        # 3 = はい/いいえ/キャンセル、32 = ？マーク。Enter で「はい（飛ばす）」になるよう安全側を先にする
        answer = rs.MessageBox(
            "{} 個のSTEPファイルは、同じ名前の .3dm が既にあります。\n\n"
            "はい：そのファイルは飛ばす（既存の .3dm を残す）\n"
            "いいえ：上書きする\n"
            "キャンセル：中止".format(exist_count),
            3 | 32, "既存の .3dm の扱い")
        if answer == ANSWER_YES:
            overwrite = False
        elif answer == ANSWER_NO:
            overwrite = True
        else:
            print("中止しました。")
            return

    print("合計 {} 個のSTEPファイルを検出しました。変換を開始します...".format(len(target_files)))

    # 3. ループ処理
    results = []  # (STEPファイル, 結果, 詳細)
    rs.EnableRedraw(False)
    try:
        for i, (root_path, filename) in enumerate(target_files):
            step_full_path = os.path.join(root_path, filename)
            name_only = os.path.splitext(filename)[0]
            save_full_path = os.path.join(root_path, name_only + ".3dm")

            print("[{}/{}] 処理中: {}".format(i + 1, len(target_files), step_full_path))

            if os.path.exists(save_full_path) and not overwrite:
                results.append((step_full_path, "スキップ", "同じ名前の .3dm が既にある"))
                continue

            results.append(convert_one(step_full_path, save_full_path))
    finally:
        # 4. 終了処理（途中で止まっても必ず元に戻す）
        rs.EnableRedraw(True)
        rs.DocumentModified(False)
        rs.Command("_-New _None", echo=False)

    report(folder_path, results)


def convert_one(step_full_path, save_full_path):
    """1ファイルを変換し、(STEPファイル, 結果, 詳細) を返す"""
    # 前のファイルの中身が残らないよう、空の図面にしてから開く
    rs.DocumentModified(False)
    rs.Command("_-New _None", echo=False)

    # パスにスペースが含まれる場合を考慮してダブルクォーテーションで囲む
    rs.Command('_-Open "{}" _Enter'.format(step_full_path), echo=False)

    if not rs.AllObjects():
        return (step_full_path, "失敗", "開けなかった、または中身が空")

    # 上書きのときは、保存に失敗しても元に戻せるよう既存の .3dm を一時的に退避する
    backup_path = None
    try:
        if os.path.exists(save_full_path):
            backup_path = save_full_path + ".bak_convert"
            os.replace(save_full_path, backup_path)

        rs.Command('_-SaveAs "{}" _Enter'.format(save_full_path), echo=False)

        if os.path.exists(save_full_path) and os.path.getsize(save_full_path) > 0:
            if backup_path:
                os.remove(backup_path)
                return (step_full_path, "成功", "上書き")
            return (step_full_path, "成功", "")

        if backup_path:
            os.replace(backup_path, save_full_path)
        return (step_full_path, "失敗", "保存できなかった")
    except OSError as e:
        return (step_full_path, "失敗", "ファイル操作エラー: {}".format(e))


def report(folder_path, results):
    """結果を画面に出し、選んだフォルダに記録CSVを残す"""
    ok = sum(1 for r in results if r[1] == "成功")
    skip = sum(1 for r in results if r[1] == "スキップ")
    ng = [r for r in results if r[1] == "失敗"]

    print("変換が終わりました。成功 {} / スキップ {} / 失敗 {}".format(ok, skip, len(ng)))
    for r in ng:
        print("  失敗: {}（{}）".format(r[0], r[2]))

    log_name = "変換結果_{}.csv".format(datetime.datetime.now().strftime("%Y%m%d_%H%M%S"))
    log_path = os.path.join(folder_path, log_name)
    try:
        with open(log_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.writer(f)
            writer.writerow(["STEPファイル", "結果", "詳細"])
            writer.writerows(results)
        log_msg = "記録: " + log_path
    except OSError as e:
        log_msg = "記録ファイルを保存できませんでした: {}".format(e)
    print(log_msg)

    rs.MessageBox(
        "成功 {} / スキップ {} / 失敗 {}\n\n{}".format(ok, skip, len(ng), log_msg),
        0, "STEP→3dm 変換結果")


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("STEP変換", batch_convert_step_to_3dm_recursive)
