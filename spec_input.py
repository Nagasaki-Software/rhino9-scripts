#! python3
# -*- coding: utf-8 -*-
"""選んだ部品に、ユーザーテキスト（サイズ・型番・メーカ・分類）をまとめて入力する"""
import Rhino
import rhinoscriptsyntax as rs

# 設定するキー（並び順も入力画面の順になります）
KEYS = ["サイズ", "型番", "メーカ", "分類"]


def add_spec_user_text():
    # 1. オブジェクトの選択（事前選択も可）
    obj_ids = rs.GetObjects("ユーザーテキストを追加するオブジェクトを選択してください", preselect=True)
    if not obj_ids:
        print("オブジェクトが選択されていません。処理を中止します。")
        return

    # 2. 入力欄の初期値：選んだ部品がみな同じ値なら、その値を表示する
    labels = []
    defaults = []
    for key in KEYS:
        found = set(rs.GetUserText(obj_id, key) or "" for obj_id in obj_ids)
        if len(found) == 1:
            labels.append(key)
            defaults.append(found.pop())
        else:
            labels.append(key + "（部品ごとに異なる）")
            defaults.append("")

    # 3. コマンド欄で 1 項目ずつ聞く（rs.PropertyListBox はインターネットに接続できないパソコンの Rhino で落ちた（coreclr.dll）ため）。
    #    空白を含む型番も入れられるよう、Enter までを 1 つの文字列として受け取る。Enter だけなら変更しない
    print("各項目の値を入力してください。Enter だけ押すと、その項目は変更しません。Esc でやめます。")
    results = []
    for label, default in zip(labels, defaults):
        gs = Rhino.Input.Custom.GetString()
        gs.SetCommandPrompt(label + "（Enter で変更しない）")
        if default:
            gs.SetDefaultString(default)
        gs.AcceptNothing(True)
        r = gs.GetLiteralString()
        text = gs.StringResult() if r == Rhino.Input.GetResult.String else ""
        gs.Dispose()
        if r == Rhino.Input.GetResult.Cancel:
            print("キャンセルされました。")
            return
        results.append(text)

    # 4. 値の適用（空欄は変更しない）
    rs.EnableRedraw(False)
    count = 0
    for obj_id in obj_ids:
        changed = False
        for key, value in zip(KEYS, results):
            value = (value or "").strip()
            if not value:
                continue
            if rs.GetUserText(obj_id, key) != value:
                rs.SetUserText(obj_id, key, value)
                changed = True
        if changed:
            count += 1
    rs.EnableRedraw(True)

    print("完了: {}個のオブジェクトのユーザーテキストを更新しました（選択 {}個）。".format(count, len(obj_ids)))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("スペック入力", add_spec_user_text)
