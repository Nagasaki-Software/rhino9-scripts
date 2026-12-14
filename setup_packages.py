#! python3
# -*- coding: utf-8 -*-
"""圧損ボタン（pressure_drop.py）で使う部品（fluids・CoolProp と、一緒に要る numpy・scipy）を Rhino に入れる

使い方: Rhino のスクリプトエディタでこのファイルを開いて実行する（PC ごとに 1 回）。
  - 「Rhino に入れる」：このフォルダに wheels フォルダがあれば、そこから入れる（インターネットを使わない）。
    無ければインターネットから入れる。
  - 「インターネットに接続できないパソコン用に部品のファイルを用意する」：このフォルダの wheels に部品のファイル（約 61 MB）を落としておく。
    スクリプトのフォルダごとインターネットに接続できないパソコンに持っていき、そこで「Rhino に入れる」を動かす。
入れる場所は Rhino 専用の部品の置き場所（~/.rhinocode/…/site-envs/default-…）。PC のほかの Python には入らない。
Rhino の「Python 3 ランタイムをリセット」をすると消えるので、そのときはもう一度動かす。
"""
import glob
import importlib
import os
import subprocess
import sys

import rhinoscriptsyntax as rs

TITLE = "圧損の部品"
PACKAGES = ["fluids==1.3.1", "CoolProp==8.1.0", "numpy==2.5.5", "scipy==1.18.1"]
HERE = os.path.dirname(os.path.abspath(__file__))
WHEELS = os.path.join(HERE, "wheels")
NO_WINDOW = 0x08000000


def env_python():
    """Rhino の部品の置き場所の python.exe。動いている Rhino の sys.path から探し、無ければ ~/.rhinocode から探す"""
    for p in sys.path:
        parts = os.path.normpath(p).split(os.sep)
        hit = [i for i, x in enumerate(parts) if x.startswith("default-") and i > 0 and parts[i - 1] == "site-envs"]
        if hit:
            exe = os.path.join(os.sep.join(parts[:hit[0] + 1]), "Scripts", "python.exe")
            if os.path.isfile(exe):
                return exe
    found = sorted(glob.glob(os.path.join(os.path.expanduser("~"), ".rhinocode", "py3*-rh9", "site-envs",
                                          "default-*", "Scripts", "python.exe")))
    return found[-1] if found else None


def base(py):
    return [py, "-I", "-m", "pip", "--isolated", "--no-color", "--disable-pip-version-check"]


def pip_args(py, wheels, dry_run=False):
    args = base(py) + ["install", "--progress-bar", "off", "--no-warn-script-location"]
    if dry_run:
        args.append("--dry-run")
    if wheels and os.path.isdir(wheels):
        args += ["--no-index", "--find-links", wheels]
    return args + PACKAGES


def download_args(py, dest):
    return base(py) + ["download", "--progress-bar", "off", "--only-binary=:all:", "-d", dest] + PACKAGES


def run_pip(args):
    r = subprocess.run(args, capture_output=True, encoding="utf-8", errors="replace", creationflags=NO_WINDOW)
    return r.returncode, (r.stdout or "") + (r.stderr or "")


def setup_packages():
    py = env_python()
    if not py:
        rs.MessageBox("Rhino の部品の置き場所が見つかりませんでした。Rhino のスクリプトエディタで、Python 3 のスクリプトを"
                      "1 回動かしてから、もう一度動かしてください。", 48, TITLE)
        return
    jobs = ["Rhino に入れる", "インターネットに接続できないパソコン用に部品のファイルを用意する（wheels フォルダ）"]
    job = rs.ListBox(jobs, "どちらをしますか？", TITLE, jobs[0])
    if job is None:
        return
    if job == jobs[0]:
        where = "wheels フォルダから" if os.path.isdir(WHEELS) else "インターネットから"
        print("部品を{}入れています（数分かかることがあります）...".format(where))
        code, text = run_pip(pip_args(py, WHEELS))
        if code == 0:
            importlib.invalidate_caches()
            rs.MessageBox("入りました。圧損ボタンを使えます。", 64, TITLE)
        else:
            print(text)
            rs.MessageBox("入れられませんでした。コマンド欄の最後のほうに理由が出ています。\n"
                          "インターネットにつながらないときは、インターネットに接続できるパソコンで「インターネットに接続できないパソコン用に部品のファイルを用意する」を動かし、"
                          "wheels フォルダごと持ってきてください。", 48, TITLE)
    else:
        print("部品のファイルを落としています（約 61 MB）...")
        code, text = run_pip(download_args(py, WHEELS))
        if code == 0:
            rs.MessageBox("{} に用意しました。スクリプトのフォルダごとインターネットに接続できないパソコンに持っていき、"
                          "そこでこのファイルを動かして「Rhino に入れる」を選んでください。".format(WHEELS), 64, TITLE)
        else:
            print(text)
            rs.MessageBox("落とせませんでした。コマンド欄の最後のほうに理由が出ています。", 48, TITLE)


if __name__ == "__main__":
    setup_packages()
