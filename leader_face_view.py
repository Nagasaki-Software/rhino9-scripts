#! python3
# -*- coding: utf-8 -*-
"""DimUserText で作った型番の引出線を、Perspective でも常に画面のほうを向くようにする"""
import rhinoscriptsyntax as rs
import scriptcontext as sc
import Rhino
import System

# 画面に向ける専用の注釈スタイル名（他の寸法・文字の向きは変えない）
STYLE_NAME = "型番引出線_画面向き"


def get_face_view_style():
    """専用スタイルを用意する（無ければ今のスタイルを元に作る）"""
    style = sc.doc.DimStyles.FindName(STYLE_NAME)
    if style is None:
        style = sc.doc.DimStyles.Current.Duplicate(STYLE_NAME, System.Guid.Empty, System.Guid.Empty)
        style.LeaderTextOrientation = Rhino.DocObjects.TextOrientation.InView
        style.TextOrientation = Rhino.DocObjects.TextOrientation.InView
        sc.doc.DimStyles.Add(style, False)
    elif style.LeaderTextOrientation != Rhino.DocObjects.TextOrientation.InView:
        style = style.Duplicate()
        style.LeaderTextOrientation = Rhino.DocObjects.TextOrientation.InView
        style.TextOrientation = Rhino.DocObjects.TextOrientation.InView
        sc.doc.DimStyles.Modify(style, style.Id, True)
    return STYLE_NAME


def is_usertext_leader(obj_id):
    """DimUserText の引出線（中身が %<UserText(...)>% の引出線）か"""
    if not rs.IsLeader(obj_id):
        return False
    text = rs.coercerhinoobject(obj_id).Geometry.PlainTextWithFields or ""
    return "%<UserText(" in text


def leader_face_view():
    ids = rs.GetObjects(
        "画面に向けたい引出線を選択してください（Enter だけ押すと、DimUserText の引出線すべて）",
        rs.filter.annotation, preselect=True)
    if ids:
        targets = [i for i in ids if rs.IsLeader(i)]
    else:
        targets = [i for i in (rs.AllObjects() or []) if is_usertext_leader(i)]

    if not targets:
        print("対象の引出線がありませんでした。")
        return

    style_name = get_face_view_style()
    rs.EnableRedraw(False)
    for obj_id in targets:
        rs.DimensionStyle(obj_id, style_name)
    rs.EnableRedraw(True)
    rs.Redraw()

    print("完了: {} 本の引出線を画面向き（注釈スタイル「{}」）にしました。".format(len(targets), style_name))


if __name__ == "__main__":
    import os, sys
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import busy  # 別のボタンと重なって動かないようにする
    busy.run("引出線を向ける", leader_face_view)
