#! python3
# -*- coding: utf-8 -*-
"""Rhino の起動時に Python の準備を済ませておく（何もしない）

install_toolbar.py が Rhino の「起動時コマンド」に登録する。
Rhino を起動して最初にボタンを押したときの待ち（約7秒）を、起動のときに済ませるためのもの。
"""
import rhinoscriptsyntax  # noqa: F401  最初の読み込みも起動時に済ませる
