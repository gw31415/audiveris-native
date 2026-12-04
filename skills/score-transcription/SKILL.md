---
name: score-transcription
description: >-
  Transcribe sheet-music images (PNG/JPEG/TIFF/BMP, or PDF pages rendered to images) into
  MusicXML with a vision model. The LEGATO 2 OMR model makes the main draft (its structure is
  checked first, as it can lose bars or invent staves on scans); the audiveris-native OMR CLI
  makes an optional second draft whose disagreements with LEGATO mark the bars to check
  hardest on clean engraved scores, and is the fallback draft when LEGATO 2 cannot be run. The image is the final judge: each system is read with its draft
  side by side and the draft is corrected, not rewritten. Use when the user asks to
  transcribe, digitize, or convert a score / 楽譜 image to MusicXML, or to proofread / 校正 an
  OMR (LEGATO, Audiveris) result. Works with local tools or tools on a remote host reached
  through a shell MCP (one that runs commands and reads files, images included).
---

# 楽譜画像 → MusicXML（VLM 校正）

**正本は画像、OMR の出力は下書き。** 下書きは 2 種類ある:

- **LEGATO 2（主）**: 音の中身が Audiveris より正確なので、その MusicXML を作業の土台にする（[references/legato.md](references/legato.md)）。
  ただし構造（段ごとの小節数・拍子・パート数）も誤ることがあるので、**最初に `systems --printed` で構造を確かめる**。
  測定: 組版された譜面（wish）では段・小節数とも完全だった。300dpi のスキャン（Elgar のパート譜、17 段 137 小節）では
  段数は合っていたが 137 小節中 6 小節を失い、次の誤りがあった:
  数字付きの複数小節休符「2」を 1 小節にする / 6/8 の中の短い小節（3/8）を隣とまとめる、または 7/8 と読み、その誤った拍子が
  後ろへ続く / 調の変化を読み違える / 1 パートの中で 2 段の五線がかっこでくくられた箇所から、ありもしない五線（ピアノの大譜表）を
  作り出し、それが曲の終わりまで続く（このときは作り出されたパートを消す）。
  中身はスキャンで 137 小節中 85 小節（62%）が正しかった（Audiveris は 33 小節、24%）。
- **audiveris-native（補助・任意）**: 組版された譜面や電子版の PDF では、2 つの下書きが食い違う小節が
  「最も注意して見る場所」の目印になる（wish では食い違った小節が LEGATO の誤り 42 か所のうち 40 か所を含んだ）。
  スキャンで Audiveris 自身の構造が崩れる譜面では目印にならない（「重点の決め方」）。
  LEGATO 2 を使えないとき（重みを取得できない、時間が無い、歌詞のように LEGATO が出力しない内容が要る）は、
  Audiveris の下書きを土台にする。

どちらの下書きも誤りを含む（下の「OMR の弱点」）ので、全小節を画像で確かめる。**最後に決めるのは画像の読み**で、
段ごとに画像と下書きを並べて見て、下書きを画像に合わせて直す（論文の知見: 視覚モデルは画像だけを渡されるより、
記号化された下書きを画像と一緒に渡されたほうが正確に読む）。
ただし**作業は下書きを直す形で進め、白紙から書き起こさない。** 小節の拍が合わない・小節数がずれる・拍子を誤認している
といった不揃いがあっても、下書きの大半の音高・音価・臨時記号・和音構成は使える。合っている部分はそのまま残し、
違う部分だけを画像に合わせて直す。下書きを丸ごと捨てるのは、その段の音符がほぼ読めていない（音符の大半が
欠けている・別の段の内容になっている）ときだけにし、その場合も段単位にとどめる。

`scripts/scoretool.py`（Python 3 標準ライブラリのみ。切り出しは Pillow か ImageMagick、`zoom` は Pillow）と
`scripts/legato_draft.py`（LEGATO の仮想環境の Python で動かす）を使う。以下 `$SKILL` はこの SKILL.md のあるディレクトリ。
手元の `scoretool.py` に `diff`・`zoom`・`graft`・`split`・`merge`・`systems`・`pages`・`delete-part`・`time` が無い（`invalid choice`）ときは
スキルの同梱版が古いので、audiveris-native リポジトリの `skills/score-transcription/scripts/scoretool.py`
（リモートなら `~/audiveris-native/` の同じパス）を使う。

## 0. 実行環境を決める

2 つの OMR は動かせる場所が違う。それぞれ確かめてから、どの下書きを作るかを決める。

- **LEGATO 2**: Python 3.12 + PyTorch（CPU でよい。Apple silicon も CPU）、メモリ 15 GB 程度、重み 1.9 GB、
  Hugging Face の gated な重みへのアクセス（利用条件への同意と認証付きの通信）が要る。
  - 手元の PC で動かすか、VPS 等でシェル系 MCP 経由で動かす（手順は [references/remote.md](references/remote.md) と同じ）。
  - 導入済みか: LEGATO のチェックアウト（例 `~/legato`）と仮想環境 `~/legato/.venv` があるか。
    無ければ導入（[references/legato.md](references/legato.md)）。導入は数 GB を落とすので、実行前にユーザーの了承を取る。
  - 速さは CPU（4 コア）で 1 段あたり 43〜48 秒と、モデルの読み込みに 1 分ほど。段数 × 48 秒を見積もってユーザーに伝える。
- **audiveris-native**: 単体のバイナリで、数十秒で終わる。
  - **ローカル**: `audiveris-native --help` が通ればそのまま。無ければ導入（[references/install.md](references/install.md)）。
  - **リモート（シェル系 MCP 経由）**: CLI が VPS 等にある場合。
    手順は [references/remote.md](references/remote.md)。以下の各コマンドはリモートで実行し、
    画像はファイルの読み取り（画像として返す道具）、テキストは実行の出力で受け取る。

どの下書きを作るか:

| 状況 | 土台 | 補助 |
|---|---|---|
| 両方動かせる、組版された譜面・電子版の PDF | LEGATO 2 | Audiveris（`diff` で食い違う小節を出す。誤りの目印になる） |
| 両方動かせる、スキャン・写真 | LEGATO 2 | Audiveris は 15 秒ほどなので流してよいが、構造が崩れていたら（下の「重点の決め方」）使わない |
| LEGATO 2 だけ | LEGATO 2 | なし（`check`・`systems --printed` と画像で重点を決める） |
| LEGATO 2 を使えない（重みを取得できない・時間が無い・資源が足りない） | Audiveris | なし |
| 歌詞がある | どちらでも | 歌詞は LEGATO が出さないので、Audiveris の `--lang` の歌詞を参考に画像から入れる |
| どちらも無理 | なし | CLI 無しで画像だけから書き起こす（手順 3 以降を、下書き無しで行う） |

入力が PDF なら、必要なページだけを画像化する。スコアとパート譜が 1 冊になった PDF などで
「バイオリンのパート譜の 1 楽章だけ」のように頼まれたら、まず全ページの縮小一覧を見て範囲を決める:

```sh
python3 $SKILL/scripts/scoretool.py pages score.pdf work/pages.png   # p1, p2, … のラベル付き一覧（スキャンの解像度も表示）
pdftoppm -r 300 -png -f 26 -l 28 score.pdf page                     # 例: 26〜28 ページだけ（page-26.png …）
ls page-*.png                                                        # 出力の名前を確かめる
```

- `pdftoppm` の出力名の番号は、PDF の総ページ数の桁数まで 0 で埋められる（10〜99 ページの PDF なら `page-01.png`、
  100 ページ以上なら `page-001.png`）。以下の例の `page-1.png` などは、`ls` で確かめた実際の名前に読み替える。

- 楽章の終わりは終止線（複縦線）、次の楽章はテンポ表示（Largo など）と新しい拍子・調で見分ける。
  楽章がページの途中で終わる・始まるなら、そのページの画像を段の境目で切ってから OMR に渡す。
- 300dpi 推奨（150dpi 未満は精度が落ちる）。写真やスキャンの PDF は埋め込み画像の解像度以上にしても細部は増えない。
- 両方の OMR に同じページ画像を渡す。

## 1. 下書きを作る

### LEGATO 2（主）

```sh
mkdir -p work
~/legato/.venv/bin/python $SKILL/scripts/legato_draft.py --repo ~/legato --out work/legato page-1.png page-2.png   # ページ順に全部
```

- 複数ページは同じ曲の連続ページとして 1 つの下書きになる。別の曲は別に実行する。
- 出力（`work/legato/`）: `systems/NNN.png`（段ごとの画像、読む順）、`systems/NNN.abc`・`systems.json`（段ごとの下書き ABC）、
  `draft.abc`（曲全体の ABC。LEGATO の本来の出力）、`draft.musicxml`（abc2xml で変換したもの。これを直す）。
- ページごとの段数が表示される。画像の段数と合っているか確かめる。最後に `WARNING: N systems were transcribed but
  draft.musicxml has M` が出たら、段をつなぐ処理が壊れた ABC で止まり、後ろの段が落ちている（[references/legato.md](references/legato.md)）。
- ABC から MusicXML への変換（abc2xml）が失敗すると、構文エラーの箇所を表示し、`%%score` 行（かっこの対応が崩れている、
  定義の無い声部を含む）を直して 1 回だけやり直す。ヘッダーの ABC でない行（例 `:Violine I`。abc2xml が音符と読み、
  1 小節目に余分な音と反復記号が入る）は変換の前にコメントにする。直したときは `repair: ...` と表示し、直した ABC を
  `draft.repaired.abc` に書く（`draft.abc` は LEGATO の出力のまま）。それでも変換できなければ終了コード 2 で止まる。
  ABC を手で直したら `legato_draft.py --repo ~/legato --from-abc 直したABC --out work/legato` で変換だけやり直せる（モデルは読まない）。
- 時間がかかるのでバックグラウンドで流し、その間に Audiveris の下書きを作る。

### audiveris-native（補助。LEGATO を使えないときは土台）

```sh
audiveris-native --debug work/debug --report work/omr.log -o work/omr.musicxml page-1.png page-2.png   # ページ順に全部
# 歌詞を読むなら --lang（Tesseract が必要。例: --lang deu, --lang ita, --lang jpn）
```

- `work/omr.log`（`--report`）は認識の報告。Audiveris のどの小節が信用できないかが分かる:
  - `## pages`: ページごとの解像度（interline = 五線の線間隔 px。11 px 未満は警告が出る。精度が全体に落ちるので、
    300dpi 以上で取り直せるならそうする）と、拍子を読めなかった・読み違えたと判断して直した記録
    （例 `no time signature read; 14 of 18 measures last 2/4 -> using 2/4`、
    `time signature read as 2/2 but ... -> using 2/4`、分母が読み分けにくいとき `time signature read as 2/2 or 2/4; ... -> using 2/4`）。これは小節の中身からの推定なので、画像で拍子を確かめる。
  - `## structure`: 小節数・番号の範囲、拍子と調の変化。画像と LEGATO の小節数と比べる。
  - `## flagged measures`: 音価の合計が拍子に合わない小節（と複数小節休符）の一覧。`m12 (page 1, S03): P1 v1
    overfull (5 of 2 quarters) [...]` の形で、小節番号・ページ・段（Audiveris の段番号。`crops` の `S03.png`）・
    パート・声部と、[ ] 内に推定原因（小節線の見落とし・余分な小節線・連符・声部割当て）が付く。
- `work/debug/<画像名>.png` は認識結果の注釈画像（赤=黒符頭、青=白符頭、緑枠=小節、水色=記号）。
  OMR が何を見落としたかを素早く見るのに使う。
- Audiveris の段・小節の番号は LEGATO と一致するとは限らない（段を余分に分ける、複数小節休符の数を誤読するなど）。
  2 つの下書きの対応づけは `diff` に任せる。

## 2. 照合用の材料を作る

```sh
D=work/legato/draft.musicxml     # LEGATO を使えないときは work/omr.musicxml
python3 $SKILL/scripts/scoretool.py zoom work/legato/systems work/crops --score $D --grid treble   # 段ごと＋2小節ごとの拡大
python3 $SKILL/scripts/scoretool.py summary $D > work/draft.txt                       # 小節ごとの要約
python3 $SKILL/scripts/scoretool.py check $D                                          # 拍の過不足など
python3 $SKILL/scripts/scoretool.py systems $D --printed 1,8,15,... --last N        # 段の頭の小節番号が印刷されていれば（下）
python3 $SKILL/scripts/scoretool.py diff $D work/omr.musicxml > work/diff.txt         # Audiveris も実行したとき
```

- **段の画像**: `zoom` は LEGATO の `systems/NNN.png` を段 `S01.png`… として写し、画像の中の小節線を探して
  2 小節ずつ拡大した `S01-1-2.png`… を作る（`--split N` で小節数、`--split 0` で段のみ）。`index.json` に段→元画像・検出小節数。
  スキャンの傾き・たわみは五線をまっすぐに直してから探す（拡大画像もまっすぐに直したもの）。拡大率は線間隔が 40px 前後になるよう
  自動で決まる（線間隔 20px の 300dpi スキャンなら 2 倍。`--upscale` で指定）。
  `--score $D` を付けると、段ごとに見つけた小節数を下書きと比べ、**食い違う段・五線が見つからない段は小節線で切らず**、
  少しずつ重なる等幅の切片 `S05-approx-1of4.png`… にする（`... but the draft has N: check the barlines in the image`）。
  切片に小節番号は付かないので、小節は自分で数える。食い違いは小節線の検出の誤りか、下書きの小節数の誤り（複数小節休符・
  短い小節）のどちらか。末尾に一致した段の数が出る（Elgar のスキャンで 17 段すべて、wish で 18 段すべて一致）。
  画像では複数小節休符の「2」は 1 小節に、小節の途中の複縦線（練習番号の位置など）は小節線に見える。そのため複数小節休符を
  2 小節に直した後のファイルや、小節の途中に複縦線がある段では、下書きが正しくても食い違って切片になる。
- **加線を読むための目盛り**: `--grid treble`（`bass`・`alto`・`tenor`）で、拡大画像の五線の線と間、上下 4 本までの加線の位置に
  音名（`E4`、`F5`、`A5` など。線は赤、間は青、加線の位置は点線）を描く。スキャンの加線・オクターブ違いの読み取りに効いた。
  音部記号は段の中で変わらない前提なので、途中で音部記号が変わる段では使わない。
- Audiveris だけのとき（LEGATO 無し）は従来どおり `crops`:
  `python3 $SKILL/scripts/scoretool.py crops work/debug work/crops page-1.png page-2.png`。`--debug` の検出結果で段 `S01.png` と
  2 小節ごとの拡大を作る。拡大は OMR が検出した小節線で切るので、小節線を見落とした段では 1 枚に 3 小節以上写る。
  LEGATO があるときは `zoom` の画像を使う（`summary` の段番号は LEGATO の段に合うため）。
- **段ごとの下書き**: LEGATO の ABC は `work/legato/systems/NNN.abc`（読み方は [references/legato.md](references/legato.md)）。
  直す対象の MusicXML のその段は `summary $D --system N`。`summary` の各小節見出しの `S<n>` が段番号で、
  `S<n>.png`（= `systems/NNN.png`）と対応する。記法は [references/notation.md](references/notation.md)。
- **構造を最初に確かめる。** 段の頭に小節番号が印刷されている譜面（パート譜に多い）では、段ごとの小節数を画像と突き合わせる。
  各段の頭の番号（最初の段は弱起なら 0、無ければ 1）を順に並べ、最後の小節番号と一緒に渡す:
  ```sh
  python3 $SKILL/scripts/scoretool.py systems $D --printed 0,5,10,16,22 --last 26
  ```
  `S03: draft m9-m13 (5)  image m10-m15 (6)  -1: draft has 1 measure(s) too few (missed barline); later draft numbers are off by -2`
  のように、どの段で何小節ずれたか（小節線の見落とし・余分、複数小節休符の数え漏れ）と、下書きの番号が
  画像の番号からいくつずれているかが分かる。段の数そのものが違うと冒頭に注意が出る。
  同時に `summary $D` の冒頭（パート数）と `check $D` の末尾（拍子の変化の一覧）を見て、画像に無いパート・拍子が無いか確かめる。
  段の途中の複縦線（練習番号の位置など）は小節の区切りではないことがある。印刷された小節番号が合う数え方を採る。
- `check` の「overfull/underfull」は音価や声部の誤り、拍子の誤認の強い手がかり（LEGATO では連符の数え違いが多い）。
  `check` は声部ごとに数える。末尾に拍子の変化の一覧が出る。
- **`diff`**（A = LEGATO、B = Audiveris。使うかどうかは下の「重点の決め方」）: 五線ごとに、発音する音の（発音位置・音高・音価）が食い違う小節の一覧と、
  1 行の説明を出す。休符・声部番号・divisions・レイアウトの違いは無視する。
  ```
  P3 Piano st1  vs  P4 Part 4: 32 of 66 bars differ
    m37(B m81): dur C5@0 4/3 vs h F5@0 4/3 vs h ...; A only B4@4/3:4/3 ...; B only B4@2:h ...
  ```
  `@2` は小節線から 4 分音符 2 つ分の位置、`dur X vs Y` は同じ音の音価の違い（A, B の順）、`A only` / `B only` は片方にしか無い音。
  ピアノが一方で 1 パート 2 五線、他方で 2 パートでも五線どうしを対応づける。五線の数が違う（Audiveris が余分なパートを作るなど）と
  `WARNING: staff counts differ` と中身による対応づけが、小節数が違うと `WARNING: bar counts differ` と
  対応の無い小節（余分・見落とした小節線、複数小節休符の数え違い）が出る。そのときの `m37(B m81)` は A と B の番号。
  対応づけた五線の片方が短い（Audiveris が 2 ページ目を別パートの 1 小節目から始めたなど）と `WARNING: ... has N bars, fewer than ...`
  が出て、足りない小節は空として比べる。
  末尾の `bars that differ in any staff` が、2 つの下書きが食い違った小節の数。

### 重点の決め方

全小節を画像で見ることは変わらない。下の材料で、どこを最も注意して見るかを決める（下書きを使うかどうかではない）。

**まず Audiveris の照合が使えるかを決める。** 次のどれかに当たれば Audiveris 自身の構造が崩れているので、`diff` で重点の
小節を選ばず、`graft` もしない。LEGATO の下書きを `check` と `systems --printed` だけを手がかりに、画像と照合して直す:
- `omr.log` の structure の小節数・パート数が LEGATO（と画像）から大きく離れている
- `omr.log` の flagged が小節の大半に及ぶ
- `diff` の `bars that differ in any staff` が比べた小節のおよそ半分を超える

Elgar のスキャンでは `diff` が 131 小節中 116 小節を食い違いとし、そのうち LEGATO が本当に誤っていたのは 38%、
Audiveris から `graft` できそうな小節は 3 つだけだった。組版された譜面（wish）では、食い違った小節が LEGATO の誤り
42 か所のうち 40 か所を含んだ。

- **`diff` で食い違う小節**（照合が使えるとき）: 少なくとも片方が誤っている。最も注意して画像を読む。どちらが正しいかは画像で決め、
  多数決や「LEGATO が主だから」で決めない。Audiveris の読みが画像と合っていれば、その小節を `graft` で持ってくる（手順 4）。
- **食い違わない小節**: 2 つの OMR が同じに読んだ。合っていることが多いが、同じ誤りをすることもある（wish では 42 か所中 2 か所）ので確かめる。
- **`omr.log` の flagged の小節**: Audiveris の拍が合わない小節。ここでの食い違いは Audiveris 側の誤りであることが多い。
  Audiveris を土台にするときは、下の「Audiveris の下書きを土台にするとき」の通りに直す。
- **`check` の overfull/underfull**（土台の下書き）: 音価・連符・声部の誤り。
- **構造が大きく崩れた下書き**（画像に無いパート、長い範囲で誤った拍子）: 直す順は
  ① 作り出されたパートを `delete-part` で消す → ② 拍子を範囲ごとに `time` で直す → ③ 段ごとの小節数を合わせる（下）→ ④ 中身。
  構造を先に直すと `check` の件数が大きく減り（Elgar ではパートを消して 143 件 → 84 件、拍子を直して 15 件）、残りが本当の音価・声部の誤りになる。
- **段ごとの小節数が画像と合わない**（`zoom` の `draft has N`、`systems --printed` のずれ）: 段ごとに画像の小節線と
  下書きの小節を対応づけ、ずれの起きた箇所だけ `split` / `merge` / `insert` / `delete` で合わせる。ずれた箇所より後ろの小節も、
  対応づけ直せば中身は使える。**構成（段ごとの小節数）を全段で先に合わせてから中身を直す**と、以後は下書きの小節と画像の小節が
  1 対 1 になり、小節番号で照合できる。`systems --printed` のずれが 0 になるまで、前の段から順に直す（直すたびに `renumber`）。
- **誤検出の記号を先に消す**: 下書きの途中の音部記号変更（`clef=F4` など）・フェルマータ・装飾音・coda/segno・
  途中の拍子変更・テンポ変更は、画像に無ければ最初に消す。特に誤った音部記号はその後の音高を全部ずらすので、
  消すだけでその段の音高の多くが正しくなる。
- **拍子の推定・補正の記録がある / 拍子が画像と違う**: 拍子を画像で確かめる。違っていれば `time` で範囲ごとに直す。
  小節の中身は拍子と独立に読まれているので、拍子を直すだけで多くの小節の拍が合うことがある。
- 食い違いや flagged が多くても（2 割を超えても）方針は同じ。直す量が増えるだけで、下書きは捨てない。

### Audiveris の下書きを土台にするとき

`omr.log` の flagged の小節は拍が合わない。まず原因を画像で見分け、**小節の中身は残したまま**原因の箇所だけ直す。
flagged でない小節は拍が合っている。画像と照合し、違う音だけ直す（多くはそのまま使える）。

- 音価の誤り（旗・連桁の本数、付点、白黒の符頭、連符の見落とし）: その音符の `type`/`duration`/`dot` を直す。
  画質の悪い譜面では「音高の列は合っていて音価だけ違う」小節が多い。音高の列はそのまま使い、音価を画像から付け直す。
- 音符・休符の欠落や余分（cue 音符・小節番号の数字・装飾音の混入など）: その音符だけ足す・消す。
- 声部の割れ: 声部番号と `backup` を直す。音高はそのまま使える。
- [ ] に「barline may have been missed」: 2 小節が 1 つにまとまっている。`split` で分ける（中身は再利用される）。
  音価が信用できないときは `--at` ではなく `--before-note N`（N 番目の音の前で分ける）を使う。
- 「barline may have been added」: 1 小節が割れている。`merge` でつなぐ。
- 複数小節休符: 数字（小節番号を読んでいることがある）を画像で確かめ、違えば休符の小節を足す・減らす。

## 3. 段ごとに画像と照合する（本作業）

まずページ全体を 1 回見て、曲の構成（パート数・各パートの五線数・調・拍子・反復/ボルタ・
ページの段数）を把握し、下書きの構成（`summary` 冒頭、LEGATO のページごとの段数、`omr.log` の structure）と
食い違わないか確かめる。段の小節数がずれていれば、その段で小節を対応づけて `split` / `merge` などで構成を先に合わせる
（中身は残す）。画像に無いパートは `delete-part` で消し、足りないパートだけは画像から書き起こす。

段の大半の小節が誤っている（音符の多くが違う・欠けている、五線や声部が別の内容になっている）ときは、その段は画像から
書き直してよい（段単位。Elgar では 2 段の五線の箇所のトゥッティ側の五線がこれに当たった）。合っている段は書き直さない。

次に段ごと（`S01`, `S02`, …）に、**その段の画像と下書きを並べて**繰り返す:

1. `S<n>.png` を見て段全体、`S<n>-a-b.png`（小節線で切れなかった段は `S<n>-approx-*.png`）で小節を拡大して見る。同時にその段の下書き
   （`systems/NNN.abc`、`summary --system n`）と、`diff` のその段の小節の行を手元に置く。
2. パート・五線・声部ごとに、小節単位で画像と下書きを突き合わせる。確認順:
   小節線の数 → 音部記号・調号・拍子の変化 → 各音の音高（加線と臨時記号、調号と小節内の臨時記号の持続）
   → 音価（符頭の白黒・旗/連桁の本数・付点・連符）→ 休符 → タイ/スラー → 強弱・発想記号・アーティキュレーション
   → 歌詞。`diff` で食い違った小節は、両方の読みを画像と比べる。
3. 違う箇所だけを直す（手順 4）。小節を丸ごと書き直すのは、その小節の音符の大半が違うときだけ。
   分からない箇所は推測で埋めず、最ももっともらしい読み（下書きの読みが妥当ならそれ）を残して「不確か」として記録する。
4. 直した段について `check` を流し、拍の過不足が無くなったことを確かめてから次の段へ。

注意:
- 画像に無いものを足さない。OMR が出した記号（特にカエスーラ・トリル・アクセント・ボルタ番号・文字）は、
  画像で確認できたものだけ残す。
- 移調楽器・オッターヴァは記譜音高のまま書く（`8va` は direction で表す）。
- パート譜の **cue 音符**（「Fl.」などと書かれた小さい音符で、下に休符がある）は他の楽器の手がかりで、このパートは
  休んでいる。既定では小さい音符を書かず、本来の休符（全休符など）だけを書く。ユーザーが cue も欲しいと言えば
  `<cue/>` 付きの音符として別声部に書く。
- **複数小節休符**: 数字の付いた休符の小節は、数字の数だけ休みの小節がある（「1」は 1 小節、「4」は 4 小節）。
  古い版では 2 小節を倍全休符（太い縦の四角）、4 小節を長休符で書くことがある。MusicXML では小節を数字の数だけ作り、
  それぞれ全小節休符（`<rest measure="yes"/>`、duration は 1 小節分）を入れ、先頭の小節の `<attributes>` に
  `<measure-style><multiple-rest>4</multiple-rest></measure-style>` を付ける。段頭の小節番号はこれを数えた番号。
- **1 人の奏者のパート譜の中の 2 段の五線**（「Solo」とトゥッティ、divisi が五線 2 段に分かれる箇所など、かっこでくくられた
  2 段）: パートは 1 つのまま、その小節の範囲だけ 2 段目の五線を持たせる（その範囲の最初の小節で `<staves>2</staves>` と
  `<clef number="2">`、上の段を staff 1、下の段を staff 2。範囲の後の最初の小節で `<staves>1</staves>` に戻す）。
  別パートにはしない。1 つの五線の中の divisi（重音・2 声）は声部 1・2 に分ける。
- ピアノ譜などの多声部は、符幹の向きで声部を分ける（上声 voice 1・下声 voice 2、下の五線は voice 5〜）。
  各声部が小節を満たすこと（足りない部分は休符、見えない休符は `<forward>` でも可）。LEGATO の下書きは
  上の五線を voice 1、下の五線を voice 2 にまとめている。そのままでよいが、同じ五線で声部が分かれる箇所は画像に合わせて分ける。

## 4. MusicXML を直す

土台の下書きを `work/score.musicxml` にコピーしてから直す（下書きの原本は残す）:

```sh
cp work/legato/draft.musicxml work/score.musicxml   # LEGATO を使えないときは work/omr.musicxml
```

小節単位で差し替えるのが安全:

```sh
python3 $SKILL/scripts/scoretool.py extract work/score.musicxml --part P1 --measures 5   # 元の XML を見る
# 直した <measure> を fix.xml に書いて
python3 $SKILL/scripts/scoretool.py replace work/score.musicxml --part P1 --measure 5 fix.xml
python3 $SKILL/scripts/scoretool.py insert  work/score.musicxml --part P1 --after 5 fix.xml   # 見落とした小節
python3 $SKILL/scripts/scoretool.py delete  work/score.musicxml --part P1 --measure 6          # 余分な小節
python3 $SKILL/scripts/scoretool.py renumber work/score.musicxml                              # 挿入/削除の後
python3 $SKILL/scripts/scoretool.py split work/score.musicxml --measure 12 --at 2   # 小節線の見落とし: 2 拍目で分ける（全パート）
python3 $SKILL/scripts/scoretool.py split work/score.musicxml --measure 12 --before-note 7   # 7 番目の音の前で分ける
python3 $SKILL/scripts/scoretool.py merge work/score.musicxml --measure 12          # 余分な小節線: 12 と 13 をつなぐ（全パート）
python3 $SKILL/scripts/scoretool.py delete-part work/score.musicxml --part P6 --part P7   # 画像に無いパートを消す
python3 $SKILL/scripts/scoretool.py delete-part work/score.musicxml --part P1 --staff 2    # 多五線パートの 2 段目を消す
python3 $SKILL/scripts/scoretool.py time work/score.musicxml --measures 105-end --time 6/8  # 誤った 7/8 を消して 6/8 に
python3 $SKILL/scripts/scoretool.py time work/score.musicxml --measures 105 --time 3/8      # m105 だけ 3/8（m106 で元の 6/8 に戻す）
# LEGATO で誤り、Audiveris で正しい小節: Audiveris の小節の音を持ってくる（diff の m37(B m81) なら）
python3 $SKILL/scripts/scoretool.py graft work/score.musicxml --part P3 --measure 37 --staff 1 \
    work/omr.musicxml --from-part P4 --from-measure 81
```

- `delete-part` はパートを `<part-list>` ごと消す（中身の無くなったパートのグループも消す）。`--staff N` はそのパートの全小節で
  五線 N の音符・強弱などと音部記号を消し、後ろの五線の番号を詰める。
- `time --measures A-B --time X/Y`（`B` は `end` でもよい）は、範囲の最初の小節に拍子 X/Y を置き（前と同じなら置かない）、
  範囲の中の他の拍子をすべて消し、範囲の直後の小節に元の拍子を戻す（その小節に自前の拍子があればそのまま）。全パートが対象
  （`--part` で 1 パート）。小節の中身は変えないので、その後 `check` で拍の過不足を見る。

- `split` / `merge` は中身（音符・強弱など）をそのまま移し、番号を振り直す。`--at` は小節頭からの 4 分音符数。
  分割位置をまたぐ音符があると警告して前の小節に残すので、その音符だけ直す。
- `graft` は土台の小節（多五線のパートでは `--staff` の五線だけ）の**すべての声部の**音符を、もう一方の下書きの小節の音符で
  置き換える（1 声部だけを替えることはできない）。divisions の違い（Audiveris は 24 など、abc2xml は 120）を換算し、五線・
  声部の番号を付け替える。Audiveris がピアノを 2 パートに分けていても、`--from-part` に右手のパート、`--staff 1` で上の五線に
  入れられる。**拍子は土台のまま**（土台の拍子が誤っていれば先に `time` で直す）。音部記号の変更・強弱などの direction・
  隣の小節へのタイは移さない。持ってきた音符のアーティキュレーション・装飾記号・フェルマータは、Audiveris の誤検出が多いので
  既定で捨てる（`--with-notations` で残す。タイ・スラー・連符は残る）。`summary` と画像で確かめる。同じ構造の単一五線のパートどうしで divisions も
  同じなら、`extract` した `<measure>` を `replace` してもよい。
- `replace`/`insert` は断片が整形式でなければ書き込まない。小節の追加・削除は全パートで揃える。
- MusicXML の書き方（divisions と duration、和音・backup、タイ・スラー、歌詞、強弱）は
  [references/musicxml.md](references/musicxml.md)。`divisions` は先頭小節の値を使い続ける。
- タイトル・作曲者・パート名（`<work-title>`, `<creator>`, `<part-name>`）も画像から直す。
  Audiveris は既定でタイトルに画像ファイル名を、パート名に `Part 1` を入れる。LEGATO は印刷された文字を読むが
  誤読がある（例「hen ou ish Upon a Star」）。テンポが `<metronome>` と文字（`= 88`）の両方で入ることがあるので、文字の方を消す。

## 5. 仕上げと報告

1. `check` が 0 件（弱起・最終小節の underfull は画像で確かめた上で許容）。小節数と拍子が画像と一致する。
2. 最後にもう一度全段を通して見て、直し漏れが無いか確かめる。
3. 成果物は `work/score.musicxml`（ユーザーの指定があればそこ）。ユーザーへの報告には次を含める:
   - 土台にした下書き（LEGATO 2 か Audiveris か、その理由）と、補助の下書きを使ったか
   - 2 つの下書きが食い違った小節の数（`diff` の `bars that differ in any staff`）と、そのうち Audiveris から `graft` した小節の数
     （照合を使わなかったなら、その理由）
   - 直した内容の要約（例: 「12 小節で音価、5 小節で音高、2 小節の欠落を補った、歌詞を全て入力」）
   - 不確かな箇所（小節番号・パート・理由）
   - 表現していないもの（例: 運指、ペダルの細部）
   - 下書きをどれだけ使えたか（例: 「187 小節中 150 小節は下書きのまま、30 小節は音価を部分修正、7 小節は書き直し」）と、
     Audiveris を使ったなら `omr.log` の flagged の数・拍子の推定/補正の記録

## OMR の弱点（重点的に疑うところ）

### LEGATO 2

測定（wish、組版画像。[references/legato.md](references/legato.md)）と論文の記述から。

| 項目 | 傾向 |
|---|---|
| ピアノ右手の密な和音 | wish で最も弱かった（小節の完全一致 43/66。他の五線は 57〜65/66）。和音の構成音の高さ違い・臨時記号の取り違え |
| 歌詞 | 出力されない。画像から入力する |
| 画質 | カメラで撮った・スキャンした画像は、組版された画像より精度が低い（論文。Elgar のスキャンで小節の 62% が正しかった） |
| 複数小節休符 | 数字付きの「2」を 1 小節にする（小節が減る）。1 番括弧（`ending`）と読むこともある。「1」は正しかった |
| 短い小節・拍子 | 6/8 の中の 3/8 を隣の小節とまとめる、または 7/8 と読み、その誤った拍子が後ろへ続く。`check` の末尾の拍子の一覧で見つけ、`time` で直す |
| 調の変化 | 読み違える（Elgar では G 長調に戻るところを C 長調）。調号を画像で確かめる |
| かっこでくくられた 2 段の五線 | 1 パートの中の「Solo」とトゥッティの 2 段から、ピアノの大譜表のような余分な五線（パート）を作り、それが曲の終わりまで続いて余分な音が入る。トゥッティ側の五線は音の大半が誤る。`delete-part` で消し、その範囲は画像から書く |
| ヘッダーの文字 | 楽器名などを ABC の行（`:Violine I`）として出し、変換で 1 小節目に余分な音と反復記号が入る（`legato_draft.py` がコメントにする） |
| 壊れた ABC | 段をつなぐ処理が失敗すると、後ろの段が落ちる（`legato_draft.py` が WARNING を出す）。`%%score` 行のかっこが崩れると変換が失敗する（`legato_draft.py` が直してやり直す） |
| 連符 | wish では連符の数え違いが `check` の overfull/underfull として出た |
| 文字 | タイトル・テンポ文字の誤読（`<metronome>` は正しくても文字が崩れる） |

### audiveris-native

`audiveris-native` の評価（README）からの傾向。精度の低いものほど OMR の出力を疑う。

| 項目 | 傾向 |
|---|---|
| 歌詞 | Tesseract が無いと出ない。あっても誤読・音節の割当てずれがある。画像から書き直す前提で |
| 発想記号・テンポ・タイトル | OCR 依存。3 文字未満の語は出ない。誤読が多い |
| 装飾記号（トリル・ターン・モルデント） | 適合率 0.2 程度。誤検出が多い |
| タイ | 再現率・適合率とも 0.7〜0.8。スラーとの取り違え、同音のタイの欠落 |
| アルペジオ・フェルマータ | 見落としが多い |
| 装飾音符 | 半分程度は音価・接続が誤り |
| ボルタ | 番号は連番で推定（「1.2.」などは誤る） |
| 小節線 | 小節の結合・分割の誤り。弱起の判定 |
| かっこでくくられた 2 段の五線 | 1 パートの中の 2 段を新しいパートにする。そのうえ次のページを、そのパートの 1 小節目から始めることがある（前のパートの後半が空になる） |
| divisi の段 | 1 つの五線の重音・2 声の多い段を、丸ごと 1 小節にまとめることがある（Elgar では 8 小節が 33.5 拍の 1 小節に） |
| 拍子 | 段の全五線に拍子記号が見えないと読めない。読めない・中身と食い違うときは小節の中身から推定して直す（`omr.log` の pages に記録）。2/2 と 4/4、3/4 と 6/8 のように長さが同じものは区別できない |
| 小節番号・cue 音符 | 小節番号の数字や小さい cue 音符（他パートの手がかり音符）が、複数小節休符の数・連符・音符として紛れ込むことがある |
| 暗黙の 3 連符・声部 | 小節が溢れる場合の推定。多声部の声部割当て |
| 連桁の多い速い音型・密な和音 | 音価（連桁の本数）と和音構成音の欠落 |
| 小さい五線（オッシア）・1 線譜・打楽器譜・タブ譜 | 非対応。画像から書き起こす |
| 画質 | 低解像度・傾き・かすれ・手書き、スマートフォンで撮った・スキャンした JPEG の PDF では全体に精度が落ちる（細い符幹・小さい符頭を落とし、小節線を記号と取り違える）。この場合も構成（小節線・段）と音高の目安には使えることが多いので、まず `systems --printed` で構成を合わせる |
