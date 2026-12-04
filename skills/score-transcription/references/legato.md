# LEGATO 2 で主の下書きを作る

[LEGATO 2](https://arxiv.org/abs/2607.05769)（NeurIPS 2026）は、楽譜画像を段（system）ごとに切り出して
ABC 記譜に書き起こす OMR モデル。段の検出器と書き起こしのモデルの 2 段構成で、書き起こしは前の段までの
ABC を文脈にして 1 段ずつ進む。このスキルでは主の下書きに使う（SKILL.md の手順 1）。

## 動かせる場所

- Python 3.12 と PyTorch（CPU 版でよい）。メモリは 15 GB で足りた（wish、6 ページ）。
  ディスクは仮想環境（PyTorch 込み）と重み 1.9 GB の分が要る。
- Hugging Face から重みを落とすので、初回は huggingface.co への認証付きの通信が要る（下の「重みの利用条件」）。
- GPU は不要。**Apple silicon では CPU で動かす**（公式 README: MPS では落ちるか非常に遅い）。`--device cpu` が既定。
- 手元に無ければ、VPS 等で dev-session-mcp などのシェル系 MCP 経由で動かす。流れは
  [remote.md](remote.md) と同じ（`legato_draft.py` の出力 `systems/NNN.png` を `get_image` で見る）。
- 導入はネットワークから数 GB を落とし数分かかるので、実行前にユーザーの了承を取る。

## 導入

```sh
git clone --depth 1 https://github.com/guang-yng/legato.git ~/legato
cd ~/legato
uv venv --python 3.12 -q
. .venv/bin/activate
# torch と torchvision は両方とも CPU 版の index から入れる（片方だけだと torchvision::nms が無いと言われる）
uv pip install -q torch==2.6.0 torchvision==0.21.0+cpu --index-url https://download.pytorch.org/whl/cpu
# deepspeed と wandb は学習用なので除く。PDF の画像化に pymupdf
grep -v '^deepspeed\|^wandb' requirements.txt > /tmp/legato-req.txt
uv pip install -q -r /tmp/legato-req.txt pymupdf
```

- 上の版の固定（Python 3.12、torch 2.6.0 / torchvision 0.21.0+cpu）は動作を確かめた組み合わせ。
  GPU 機では torch・torchvision を CUDA 版の対で入れ、`--device cuda` を付ける（未検証）。
- 実行は仮想環境の Python で: `~/legato/.venv/bin/python $SKILL/scripts/legato_draft.py --repo ~/legato ...`
  （`--repo` の代わりに環境変数 `LEGATO_REPO` でもよい）。

## 重みの利用条件（Hugging Face）

- 重み `guang-yang/legato-2` は gated（利用条件への同意が必要）。Hugging Face のアカウントでモデルのページを開き、
  条件に同意しておく。
- 取得は認証付きで行う: 環境変数 `HF_TOKEN`（読み取り権限のトークン）、`hf auth login`、
  または実行環境のネットワーク設定で huggingface.co への要求に認証を付ける。
  未同意・未認証だと `legato_draft.py` の最初のモデル読み込みで 401/403（gated repo）になる。
- 一度落とせば Hugging Face のキャッシュに残る。別の場所に置いたなら `--model <そのディレクトリ>`。

## ライセンス

| もの | ライセンス |
|---|---|
| 重み（書き起こしのモデル） | Llama 3.2 Community License |
| 段の検出器（YOLO） | AGPL-3.0 |
| LEGATO のコード | MIT |

利用条件はそれぞれの原文に従う。このスキルは重みを同梱せず、ユーザーが自分のアカウントで取得する。

## 速さ

- GPU なしの 4 コアで 1 段あたり 43〜48 秒（wish: 6 ページ 18 段で 13 分。Elgar のスキャン: 2 ページ 17 段で 14 分）。
  モデルの読み込みに別途 1 分ほど。
- 段数 × 48 秒を目安に、長くなるならユーザーに伝えてからバックグラウンドで流す。待つ間に Audiveris の下書きを作る。

## 出力（`legato_draft.py`）

```sh
~/legato/.venv/bin/python $SKILL/scripts/legato_draft.py --repo ~/legato --out work/legato page-1.png page-2.png
# PDF を直接渡すと全ページを 300dpi で画像化する（必要なページだけなら先に pdftoppm で画像にする。
# pdftoppm の出力名は総ページ数の桁数まで 0 埋め: 10 ページ以上の PDF なら page-01.png …）
~/legato/.venv/bin/python $SKILL/scripts/legato_draft.py --repo ~/legato --from-abc work/legato/draft.abc --out work/legato
# ↑ ABC を直した後、MusicXML への変換だけをやり直す（モデルは読まない）
```

- `systems/NNN.png`: 段ごとの画像（読む順）。校正で見る画像。`summary` の `S<n>` と番号が対応する。
- `systems/NNN.abc`、`systems.json`: 段ごとの下書き ABC。
- `draft.abc`: 曲全体の ABC（LEGATO の本来の出力）。
- `draft.musicxml`: `draft.abc` をチェックアウトの `utils/abc2xml.py` で変換したもの。これを土台に直す。
- `draft.repaired.abc`: 変換の前後に ABC を直したときだけ作られる（`draft.abc` は LEGATO の出力のまま）。直すのは次の 2 つで、
  直したら `repair: ...` と表示する:
  - ヘッダー（最初の `K:` まで）の、欄（`T:` など）でもコメントでもない行。LEGATO は楽器名を `:Violine I` のような行で出すことがあり、
    abc2xml はこれを音符として読む（1 小節目に余分な音と反復記号が入り、声部の調号が落ちる）。コメントにする。
  - abc2xml が構文エラーで止まったとき、`%%score` 行のかっこの対応を直し、`V:` の無い声部を消して 1 回だけやり直す
    （例 `%%score ( 1 2 3 4 5 { ( 6 8 ) | ( 7 10 ) }` → `%%score ( 1 2 3 4 5 ) { ( 6 8 ) | ( 7 ) }`）。
- `abc2xml.log`: abc2xml の出力と、失敗したときの構文エラー（行・列）。abc2xml 自身は構文エラーを黙って捨てるので、
  `legato_draft.py` が改めて解析して表示する。それでも変換できなければ終了コード 2 で止まり、`draft.musicxml` は作られない。

**ページごとに段を検出する。** 公式 CLI は PDF の全ページを縦 1 枚に連結してから段を検出するが、
6 ページの楽譜で 3 段しか検出できなかった。`legato_draft.py` はページごとに段を検出し、書き起こしだけを全段通しで行う。
ページごとの段数が表示されるので、画像の段数と合っているか確かめる。

`draft.musicxml`（abc2xml）の形:
- ピアノなどの大譜表は 1 パート 2 五線（`<staves>2</staves>`、上が voice 1・下が voice 2）。divisions は 120。
- 段の区切りは `<print new-system="yes"/>` として入るので、`summary` の `S<n>` は `systems/NNN.png` と一致する。
- 全小節休符は `<type>` の無い `<rest measure="yes"/>`（`summary` では `R(measure)`）。
- タイトルやテンポの文字も読むが誤読がある（例「hen ou ish Upon a Star」）。テンポは `<metronome>` と
  文字（`= 88`）の両方で出ることがある。楽器名（`<part-name>`）は印刷された名前を読む。

段の数がずれる（`legato_draft.py` が WARNING を出す）ときは、段ごとの ABC をつなぐ処理（merge）が
壊れた ABC で失敗し、途中から後ろの段が落ちている。`draft.abc` と `systems/NNN.abc` を比べ、
止まった段の ABC を直して `python ~/legato/utils/abc2xml.py draft.abc -o work/legato` で変換し直す
（出力は `draft.xml`）。

## ABC の読み方（段の下書きを画像と並べて読むため）

```
V:1 treble nm="Flute"          声部 1 の宣言（音部記号・楽器名）
%%score 1 2 { 3 | 4 }          五線の並び。{ 3 | 4 } は 3 と 4 で 1 つの大譜表（ピアノ）
L:1/8  M:4/4  K:C  Q:1/4=88    単位音価・拍子・調・テンポ
z8 | G,2 G2 F2 E2 | ... |$     z は休符、| は小節線、$ は段の終わり
```

- 音高: `C D E F G A B` が中央の C から上の 1 オクターブ、小文字 `c`〜`b` がその上、`'` で 1 オクターブ上、`,` で下
  （音部記号によらず絶対音高）。
- 臨時記号: `^` ♯、`_` ♭、`=` ♮、`^^` `__` 重嬰・重変。小節内で後ろの同じ音に持続する。
- 音価: 文字の後ろの数字が `L` の倍数（`L:1/8` なら `G2` は 4 分、`G8` は全音符、`G/` は 16 分、`G3` は付点 4 分）。
- 和音 `[gd'e']`、連符 `(3abc`（`(3:2:2` は 3 連符の比率を次の 2 音にだけ掛ける。例 `(3:2:2d2 a` は 4 分＋8 分の 3 連符）、タイ `-`、スラー `( )`、
  強弱・記号 `!f!` `!>!`、文字 `"^Allegro"`、小節中のテンポ変更 `[Q:1/4=70]`。

## 分かっている限界

- **歌詞は出力されない。** 歌詞のある楽譜では、歌詞を画像から入力する（Audiveris の `--lang` で読んだ歌詞を参考にできる）。
- 装飾音・奏法記号・アーティキュレーションの扱いは未検証。
- 論文の評価では、カメラで撮った・スキャンした画像は、清書された（組版された）画像より精度が低い。
- 壊れた ABC があると、段をつなぐ処理で後ろの段が落ちることがある（上の WARNING）。
- 段と小節数の構造は、組版された譜面では正確だったが、スキャンでは誤る（下の Elgar）。最初に `systems --printed` で確かめる。

## 測定結果（wish、66 小節、Fl/Vn/Pf）

正解の MusicXML を Verovio で 6 ページに組版した画像での測定（原本の PDF ではない）。

- 構造: 18 段すべて検出、66 小節で過不足なし。4 五線・音部記号・拍子・テンポ・楽器名も正しい。
- 小節が完全に一致した数（発音位置・音高・音価。`scoretool.py diff` と music21 による比較で同じ結果）:
  Fl 57/66、Vn 65/66、Pf 右手 43/66、Pf 左手 57/66。ピアノ右手の密な和音が最も弱い。
- 音符単位（発音位置＋音高）: Fl 189/220、Vn 229/229、Pf 右手 496/571、Pf 左手 331/388。
- 同じ画像で audiveris-native（2026-12 の版）は 110 小節（1 段目を複数小節休符 33 と読み、2 段目で余分な小節線）・
  5 パートになった。それでも `diff` で LEGATO の下書きと食い違った小節（4 五線 × 66 小節中 78）は、
  LEGATO が正解と違う 42 か所のうち 40 か所を含んでいた。

## 測定結果（Elgar「弦楽セレナード」第 1 楽章、第 1 バイオリンのパート譜、300dpi スキャン、137 小節）

出版譜の 1 ビットのスキャン（2 ページ 17 段）。正解は画像から読んで作った MusicXML（独立に検証したものではない）。

- 構造: 段数（8 段 + 9 段）は正しい。小節は 131（6 小節を失った）。
  - 数字付きの複数小節休符「2」（3 か所）をそれぞれ 1 小節にした。1 か所は 1 番括弧にもした。「1」は正しい。
  - 6/8 の中の 3/8 の小節（3 か所）: 1 つは中身は正しいが 7/8、1 つは正しい、1 つは次の 6/8 と 1 小節にまとめて 7/8 とし、
    そこから終わりまで 7/8 が続いた。
  - E 長調から G 長調に戻るところを C 長調と読んだ。
  - 「Solo」とトゥッティの 2 段の五線（21 小節）から、8 声部とピアノの大譜表のような 2 つの余分なパートを作り、
    余分なパートは曲の終わりまで続いた（後半の約 46 小節に余分な音）。`%%score` 行のかっこが崩れ、そのままでは変換できなかった。
  - ヘッダーに `:Violine I` の行を出し、変換で 1 小節目に余分な音と反復記号が入った。
- 中身（小節の完全一致。2 段の箇所は 1 段にまとめて比較）: 137 小節中 85 小節（62%）。誤りは調の読み違いによる臨時記号、
  重嬰・♯の落ち、オクターブ違い、付点・3 連符の誤り、音の欠落、divisi の下声、2 段の箇所のトゥッティ側（ほぼ全小節）。
  同じ画像で audiveris-native は 33 小節（24%）。
- Audiveris との照合: `diff` は LEGATO の 131 小節中 116 小節を食い違いとした。そのうち LEGATO が本当に誤っていたのは 44 小節
  （38%）で、Audiveris の読みが正しく `graft` に使えそうな小節は 3 つだった（持ってくると Audiveris の誤検出のテヌートも入った）。
  Audiveris 自身が 2 段の箇所を別パートにし、2 ページ目をそのパートの 1 小節目から始め、1 段を 1 小節にまとめていたため。
  このようなスキャンでは照合を使わず、LEGATO の下書きを `check` と `systems --printed` で直す（SKILL.md「重点の決め方」）。
- 速さ: 17 段で 819 秒（1 段 48 秒）、モデルの読み込み 73 秒。
