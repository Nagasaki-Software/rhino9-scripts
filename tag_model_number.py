#! python3
# -*- coding: utf-8 -*-
"""選んだ部品のユーザーテキスト「型番」を、部品の中心にテキストドットで表示する（再実行で貼り替え）"""
import rhinoscriptsyntax as rs


def update_tags_safe_mode():
    # 設定
    # ユーザーテキストのキー（ここを変えれば別の情報も出せます）
    target_key = "型番"

    # ラベル用レイヤー名
    label_layer = "_ModelNumbers"

    ids = rs.GetObjects("型番を更新したいパーツを選択してください", preselect=True)
    if not ids:
        print("オブジェクトが選択されませんでした。")
        return

    # 1. レイヤーの準備
    if not rs.IsLayer(label_layer):
        rs.AddLayer(label_layer, color=(0, 120, 255))

    # レイヤーが非表示なら強制的に表示させる
    if not rs.IsLayerVisible(label_layer):
        rs.LayerVisible(label_layer, True)

    # レイヤーがロックされていたら解除する
    if rs.IsLayerLocked(label_layer):
        rs.LayerLocked(label_layer, False)

    rs.EnableRedraw(False)

    count = 0

    for part_id in ids:
        # まずは指定通りのキーで取得
        model_num = rs.GetUserText(part_id, target_key)

        # 取れなかった場合、大文字小文字の違いを考慮して全キーを走査
        if not model_num:
            keys = rs.GetUserText(part_id)  # 全キー取得
            if keys:
                for k in keys:
                    if k.lower() == target_key.lower():
                        model_num = rs.GetUserText(part_id, k)
                        break

        # それでも値がなければスキップ
        if not model_num:
            continue

        # 2. グループ状態の確認と整理
        group_name = rs.ObjectTopGroup(part_id)

        if group_name:
            # 既にグループに入っている場合 -> その中の古いタグを消す
            members = rs.ObjectsByGroup(group_name) or []
            for member in members:
                # 自分自身は消さない（Python 3 では ID を文字にして比べる）
                if str(member) == str(part_id):
                    continue

                # タグ用レイヤーにあり、かつテキストドットなら削除
                if rs.IsTextDot(member) and rs.ObjectLayer(member) == label_layer:
                    rs.DeleteObject(member)
        else:
            # グループに入っていない場合 -> 新規グループを作成してパーツを入れる
            group_name = rs.AddGroup()
            rs.AddObjectToGroup(part_id, group_name)

        # 3. 新しいタグを作成
        bbox = rs.BoundingBox(part_id)
        if bbox:
            # 中心点（対角の2点の中点）
            center = rs.PointDivide(rs.PointAdd(bbox[0], bbox[6]), 2.0)

            new_dot = rs.AddTextDot(model_num, center)
            rs.ObjectLayer(new_dot, label_layer)

            # 4. ドットをパーツと同じグループに追加
            rs.AddObjectToGroup(new_dot, group_name)

            count += 1

    rs.EnableRedraw(True)
    rs.Redraw()

    print("完了: {} 個のパーツにタグを作成・更新しました。".format(count))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("型番の札", update_tags_safe_mode)
