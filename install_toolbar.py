#! python3
# -*- coding: utf-8 -*-
"""ツールバー「配管スクリプト」を作って出す（PC ごと・置き場所を変えたときに1回実行する）

使い方:
  1. スクリプト一式（.py・.csv・icons フォルダ）を、日本語や空白を含まないフォルダにまとめて置く
  2. Rhino でこのファイルを実行する（ScriptEditor で開いて実行）
  3. 同じフォルダに RhinoPiping.rui ができて、ツールバーが出る。次に Rhino を起動したときも出たまま
もう一度実行すると、前のツールバーを閉じて作り直す（フォルダを移したときもこれで直る）。
ボタンを押すと、このフォルダのスクリプトを `_-ScriptEditor _R` で動かす。
あわせて Rhino の「起動時コマンド」に warmup.py を登録し、最初のボタンの待ち（Python の準備）を起動時に済ませる。
新しい図面のひな形がミリでなければ、Small Objects - Millimeters（許容差 0.001 mm）にする。
Rhino は終わるときに自分の設定で設定ファイルを書き直すので、Rhino の中からは書けない。
そこで見張り役（PowerShell）を出し、Rhino を閉じた直後に設定ファイルを書き換える。
"""
import base64
import glob
import os
import subprocess
import uuid
from xml.sax.saxutils import escape

import Rhino

FOLDER = os.path.dirname(os.path.abspath(__file__))
NAME = "RhinoPiping"          # ツールバーファイルの名前（Rhino の「ツールバー」の一覧に出る）
TITLE = "配管スクリプト"      # ツールバーの名前
RUI = os.path.join(FOLDER, NAME + ".rui")
ICONS = os.path.join(FOLDER, "icons")
WARMUP = os.path.join(FOLDER, "warmup.py")
NS = uuid.UUID("6c1f0e52-3a7d-4b8e-9f21-5d4c3b2a1908")
DARK = (("#262626", "#E6E6E6"), ("#FAFAFA", "#3A3A3A"))  # 暗い画面用に、線と紙の色を入れ替える

# None は区切り。並びは作業の順
TOOLS = [
    ("part_browser", "部品を選ぶ", "Parts フォルダの部品を一覧から選び、立体で見て、口につないで置く"),
    ("step_to_3dm", "STEP変換", "フォルダ内の STEP を 3dm に一括変換"),
    ("part_import", "部品の取り込み", "STEP を表どおりに 3dm にして、部品の情報を入れ、Parts の決まったフォルダに置く"),
    ("spec_input", "スペック入力", "選んだ部品に型番・サイズ・メーカ・分類を入れる"),
    ("make_flange", "フランジ", "JIS のフランジを作る"),
    ("make_weld_fitting", "溶接継手", "溶接継手（エルボ・レジューサ・チーズ）を作る"),
    None,
    ("connect_parts", "部品をつなぐ", "口を2回クリックして部品をつなぐ"),
    ("flip_part", "前後入れ替え", "部品の前後を入れ替える・向きを変える"),
    ("tube_route", "チューブ・管", "口から口へチューブ・管を引く"),
    ("line_to_pipe", "線から管", "描いた折れ線から溶接の管とエルボを作る"),
    ("flange_bolts", "ボルト", "重ねたフランジにボルト・ナット・ガスケットを描く"),
    None,
    ("tag_model_number", "型番の札", "部品に型番の札を貼る"),
    ("leader_face_view", "引出線を向ける", "型番の引出線を画面のほうへ向ける"),
    None,
    ("check_open_ports", "つなぎ忘れ", "つながっていない口に札を付ける"),
    ("check_clash", "ぶつかり", "部品どうしのぶつかりを見つける"),
    ("check_mismatch", "食い違い", "ねじ・フランジ・太さ・材質の食い違いを見つける"),
    ("clear_marks", "札を消す", "つなぎ忘れ・ぶつかり・食い違い・線から管・圧損・アイソメ図の札と印を全て消す"),
    None,
    ("line_number", "ライン番号", "つながった部品にライン番号を入れる"),
    ("pressure_drop", "圧損", "クリックした 2 つの部品の間の流れ道の圧損を計算する（CSV に内訳）"),
    ("export_bom", "部品表", "部品表 CSV を書き出す"),
    ("explode_view", "分解図", "選んだ部品を引き離した分解図（立体と線画）を作る"),
    ("export_3dpdf", "3D PDF", "図面全体を 3D PDF に書き出す（1 ページ目は 3D、2 ページ目から部品表）"),
    ("spool", "スプール図", "スプールに分けて番号・線画・部品一覧を作る"),
    ("iso_drawing", "アイソメ図", "ライン番号ごとに、寸法入りのアイソメ図（単線図）と部品の表を作る"),
]


def gid(key):
    """いつも同じ ID（作り直しても、Rhino が覚えたツールバーの位置などが引き継がれる）"""
    return str(uuid.uuid5(NS, key))


def text(tag, value, indent):
    return '{0}<{1}>\n{0}  <locale_1041>{2}</locale_1041>\n{0}</{1}>\n'.format(indent, tag, escape(value))


def svg_of(name):
    path = os.path.join(ICONS, name + ".svg")
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8") as f:
        light = f.read().strip()
    dark = light
    for a, b in DARK:
        dark = dark.replace(a, b)
    return light, dark


def build(tools):
    """ツールバーファイルの中身（XML）"""
    bar, group = gid("toolbar"), gid("group")
    items, macros, icons = [], [], []
    for n, t in enumerate(tools):
        if t is None:
            items.append('      <tool_bar_item guid="{}" button_style="spacer" />\n'.format(gid("sep{}".format(n))))
            continue
        name, label, tip = t
        macro, icon = gid("macro/" + name), gid("icon/" + name)
        items.append('      <tool_bar_item guid="{}">\n{}        <left_macro_id>{}</left_macro_id>\n      </tool_bar_item>\n'.format(
            gid("item/" + name), text("text", label, "        "), macro))
        script = '! _-ScriptEditor _R "{}"'.format(os.path.join(FOLDER, name + ".py"))
        macros.append('    <macro_item guid="{}" bitmap_id="{}">\n{}{}{}{}      <script>{}</script>\n    </macro_item>\n'.format(
            macro, icon, text("text", label, "      "), text("tooltip", "{}（{}.py）".format(tip, name), "      "),
            text("button_text", label, "      "), text("menu_text", label, "      "), escape(script)))
        svg = svg_of(name)
        if svg:
            icons.append('    <icon guid="{}" name="{}.svg">\n      <light>{}</light>\n      <dark>{}</dark>\n    </icon>\n'.format(
                icon, name, svg[0], svg[1]))
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<RhinoUI major_ver="5" minor_ver="0" guid="{root}" localize="False" default_language_id="1041">\n'
        '  <extend_rhino_menus />\n  <menus />\n'
        '  <tool_bar_groups>\n'
        '    <tool_bar_group guid="{group}" dock_bar_guid32="00000000-0000-0000-0000-000000000000" dock_bar_guid64="{dock}"'
        ' active_tool_bar_group="{bar}" single_file="False" hide_single_tab="False" point_floating="300,200">\n'
        '{gtext}'
        '      <tool_bar_group_item guid="{gitem}" major_version="1" minor_version="1">\n{gtext2}'
        '        <tool_bar_id>{bar}</tool_bar_id>\n      </tool_bar_group_item>\n'
        '    </tool_bar_group>\n  </tool_bar_groups>\n'
        '  <tool_bars>\n    <tool_bar guid="{bar}" bitmap_id="{baricon}">\n{btext}{items}    </tool_bar>\n  </tool_bars>\n'
        '  <macros>\n{macros}  </macros>\n'
        '  <icons>\n{icons}  </icons>\n'
        '  <bitmaps>\n    <small_bitmap item_width="16" item_height="16" />\n'
        '    <normal_bitmap item_width="24" item_height="24" />\n    <large_bitmap item_width="32" item_height="32" />\n  </bitmaps>\n'
        '  <scripts />\n</RhinoUI>\n'
    ).format(root=gid("file"), group=group, dock=gid("dock"), bar=bar, gitem=gid("groupitem"),
             gtext=text("text", TITLE, "      "), gtext2=text("text", TITLE, "        "),
             baricon=gid("icon/tube_route"), btext=text("text", TITLE, "      "),
             items="".join(items), macros="".join(macros), icons="".join(icons))


def close_old():
    """前に開いたこのツールバーを閉じる（別のフォルダから開いたものも）。閉じた数"""
    files = Rhino.RhinoApp.ToolbarFiles
    old = [f for f in files if f.Name == NAME or os.path.normcase(f.Path or "") == os.path.normcase(RUI)]
    for f in old:
        f.Close(False)
    return len(old)


STARTUP_LOG = os.path.join(os.environ.get("TEMP", FOLDER), "RhinoPiping_startup.log")
TEMPLATE = "Small Objects - Millimeters.3dm"  # 新しい図面のひな形（ミリ・許容差 0.001 mm）

# 見張り役：Rhino が終わるのを待って、設定ファイルを書き換える
#   起動時コマンド：warmup.py の1行を入れる（前に入れた warmup.py の行は入れ替え、ほかの行は残す）
#   既定のひな形：ミリのひな形にする
WATCHER = r"""
$log = '{log}'
try {{
  Wait-Process -Id {pid} -ErrorAction SilentlyContinue
  Start-Sleep -Seconds 2
  $p = '{path}'; $line = '{line}'; $template = '{template}'
  $x = New-Object System.Xml.XmlDocument
  $x.Load($p)
  $top = $x.SelectSingleNode('/settings/settings')
  function Child($parent, $tag, $key) {{
    $n = $parent.SelectSingleNode($tag + "[@key='" + $key + "']")
    if (-not $n) {{ $n = $x.CreateElement($tag); $n.SetAttribute('key', $key); [void]$parent.AppendChild($n) }}
    return $n
  }}
  $opt = Child $top 'child' 'Options'
  if ($line) {{
    $e = Child (Child $opt 'child' 'General') 'entry' 'StartupCommands'
    $keep = @($e.InnerText -split "`r?`n" | Where-Object {{ $_.Trim() -and -not $_.Trim().ToLower().EndsWith('warmup.py"') }})
    $e.InnerText = (@($keep) + $line) -join "`n"
  }}
  if ($template) {{
    (Child (Child $opt 'child' 'FileSettings') 'entry' 'DefaultTemplateFile').InnerText = $template
  }}
  $ws = New-Object System.Xml.XmlWriterSettings
  $ws.Indent = $true; $ws.Encoding = New-Object System.Text.UTF8Encoding($true)
  $w = [System.Xml.XmlWriter]::Create($p, $ws); $x.Save($w); $w.Close()
  "$(Get-Date) ok: [$line] [$template]" | Out-File -FilePath $log -Encoding utf8
}} catch {{
  "$(Get-Date) error: $_" | Out-File -FilePath $log -Encoding utf8
}}
"""


def settings_file():
    """Rhino の設定ファイル（%APPDATA%/McNeel/Rhinoceros/9.0/settings/settings-Scheme__Default.xml）"""
    scheme = (getattr(Rhino.RhinoApp, "SchemeName", None) or "Default").split(":")[-1].strip()  # "Scheme: Default"
    return os.path.join(os.environ.get("APPDATA", ""), "McNeel", "Rhinoceros", "{}.0".format(Rhino.RhinoApp.ExeVersion),
                        "settings", "settings-Scheme__{}.xml".format(scheme))


def rhino_setting(child, key):
    """今の Rhino の設定（起動したときに設定ファイルから読んだ値）"""
    return Rhino.PersistentSettings.RhinoAppSettings.GetChild("Options").GetChild(child).GetString(key, "") or ""


def startup_job():
    """起動時コマンドに入れる1行（要らなければ ""）と、表示する文"""
    if not os.path.isfile(WARMUP):
        return "", "起動時の準備は設定しませんでした（warmup.py が見つかりません）。"
    line = '_-ScriptEditor _R "{}"'.format(WARMUP)
    if line in rhino_setting("General", "StartupCommands").splitlines():
        return "", "起動時の準備（最初のボタンをすぐ動かす設定）は、もう入っています。"
    return line, "Rhino を閉じたときに、起動時の準備（最初のボタンをすぐ動かす設定）を入れます。"


def template_job():
    """既定のひな形にするファイル（要らなければ ""）と、表示する文"""
    now = rhino_setting("FileSettings", "DefaultTemplateFile")
    if "millimeters" in os.path.basename(now).lower():
        return "", "新しい図面のひな形は、もうミリ単位です（{}）。".format(os.path.basename(now))
    folders = [os.path.dirname(now)] if now else []
    folders += glob.glob(os.path.join(os.environ.get("APPDATA", ""), "McNeel", "Rhinoceros",
                                      "{}.0".format(Rhino.RhinoApp.ExeVersion), "Localization", "*", "Template Files"))
    for d in folders:
        path = os.path.join(d, TEMPLATE)
        if os.path.isfile(path):
            return path, "Rhino を閉じたときに、新しい図面のひな形を {}（ミリ・許容差 0.001 mm）にします。".format(TEMPLATE[:-4])
    return "", "ひな形 {} が見つからないので、新しい図面のひな形は変えませんでした。".format(TEMPLATE)


def set_settings():
    """起動時の準備とひな形を、Rhino を閉じた直後に入れる。表示する文のリスト"""
    line, m1 = startup_job()
    template, m2 = template_job()
    if not (line or template):
        return [m1, m2]
    path = settings_file()
    if not os.path.isfile(path):
        return ["Rhino の設定ファイルが見つからないので、起動時の準備とひな形は設定しませんでした（{}）。".format(path)]

    def q(s):
        return s.replace("'", "''")
    script = WATCHER.format(log=q(STARTUP_LOG), pid=os.getpid(), path=q(path), line=q(line), template=q(template))
    enc = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    subprocess.Popen(["powershell.exe", "-NoProfile", "-NonInteractive", "-WindowStyle", "Hidden", "-EncodedCommand", enc],
                     creationflags=0x08000000 | 0x00000200, close_fds=True)  # 窓を出さない・Rhino と別に動く
    return [m1, m2, "次に Rhino を起動したときから効きます。"]


def install_toolbar():
    tools, missing, no_icon = [], [], []
    for t in TOOLS:
        if t is not None and not os.path.isfile(os.path.join(FOLDER, t[0] + ".py")):
            missing.append(t[0] + ".py")
            continue
        if t is not None and svg_of(t[0]) is None:
            no_icon.append(t[0])
        if t is None and (not tools or tools[-1] is None):
            continue  # 区切りが続かないように
        tools.append(t)
    while tools and tools[-1] is None:
        tools.pop()
    if not tools:
        print("このフォルダにスクリプトが見つかりません: " + FOLDER)
        return False
    closed = close_old()
    try:
        with open(RUI, "w", encoding="utf-8", newline="\r\n") as f:
            f.write(build(tools))
    except OSError as e:
        print("ツールバーのファイルを書けませんでした（書き込みできないフォルダではありませんか？）: {}".format(e))
        return False
    tf = Rhino.RhinoApp.ToolbarFiles.Open(RUI)
    if tf is None:
        print("ツールバーを開けませんでした: " + RUI)
        return False
    for i in range(tf.GroupCount):
        tf.GetGroup(i).Visible = True
    count = sum(1 for t in tools if t is not None)
    if missing:
        print("見つからないのでボタンにしなかったスクリプト: " + "、".join(missing))
    if no_icon:
        print("アイコンが無いボタン（icons フォルダを確かめてください）: " + "、".join(no_icon))
    print("完了: ツールバー「{}」にボタン {} 個を{}しました（{}）".format(TITLE, count, "作り直" if closed else "登録", RUI))
    for m in set_settings():
        print(m)
    return True


if __name__ == "__main__":
    install_toolbar()
