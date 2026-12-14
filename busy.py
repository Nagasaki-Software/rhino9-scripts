# -*- coding: utf-8 -*-
"""ツールバーのボタンが重なって動かないようにする「使用中」の札（各スクリプトの最後から使う）

Rhino 9 では、スクリプトがクリックや Enter を待っているあいだに別のボタンを押すと、
前のスクリプトが止まらずに、新しいスクリプトが上に重なって始まる（ボタンの「!」が効かない）。
札が立っているあいだに始まったスクリプトは、何もせずに終わる。札は Rhino を閉じれば消える。
"""
import scriptcontext as sc

KEY = "rhino_piping_busy"


def run(label, fn):
    """札が無ければ札を立てて fn() を動かし、終わったら（エラーでも）札を外す"""
    now = sc.sticky.get(KEY)
    if now:
        print("「{}」が途中です。Enter か Esc で終えてから、もう一度押してください。"
              "（何も動いていないのにこう出るときは、Rhino を起動し直してください）".format(now))
        return
    sc.sticky[KEY] = label
    try:
        fn()
    finally:
        sc.sticky.pop(KEY, None)
