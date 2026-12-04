# リモートの CLI を使う（シェル系 MCP 経由）

CLI を手元に入れず、VPS 等に置いた `audiveris-native` をシェル系 MCP 経由で使う手順。
道具の名前は、Rex の MCP 橋渡し（Cloudflare の MCP ポータル経由で `<host>_` の接頭辞が付く）の例で書く:
`exec`（`sh -c` で実行し、端末の出力と終了コードを返す。時間切れのときはセッションが残る）、
`capture`（残ったセッションの出力を読む）、`kill`（セッションを消す）、
`file_read`（画像は画像として、ほかはテキストで返す）、`file_write`（テキストか base64 で書く）。
他の MCP でも「コマンド実行」「出力の読み直し」「ファイルの読み書き（画像を含む）」に読み替えれば同じ流れになる。

## サーバー側の準備（1 回だけ）

```sh
cargo install --locked --git https://github.com/gw31415/audiveris-native        # CLI
git clone --depth 1 https://github.com/gw31415/audiveris-native ~/audiveris-native  # scoretool.py 用
# 任意: 歌詞 OCR と切り出し
sudo apt install tesseract-ocr tesseract-ocr-deu python3-pil   # または imagemagick
```

MCP からの実行で PATH が通らないことに備え、`~/.cargo/bin/audiveris-native` と
`~/audiveris-native/skills/score-transcription/scripts/scoretool.py` は絶対パス（`$HOME/...`）で呼ぶ。
更新は同じ `cargo install` と `git -C ~/audiveris-native pull`。

## 流れ

以下の実行はすべて `exec(command="...", cwd=DIR)`。`exec` が時間切れで返ったら、同じコマンドを出し直さず
`capture` で終わりまで読み、読み終えたら `kill` でそのセッションを消す。
出力は端末の画面を読み取ったもので、標準出力と標準エラーは分かれず、長い行は折り返される。
正確に読みたい出力は `> out.txt` に書いて `file_read` で読む。

1. **作業ディレクトリ**: `mkdir -p ~/scores/<曲名>` を作り、以後の `exec` の `cwd` にする（`file_read` / `file_write` のパスもその下の絶対パス）。

2. **画像を置く**（どれか）:
   - ユーザーがチャットに添付したファイル: 会話側のサンドボックスで base64 にし、`file_write(path=DIR/score.pdf, base64=...)` で書く。
     大きいファイルは必要なページだけ先にサンドボックスで切り出すか、PNG に変換してから送る。
   - URL で公開されている: `curl -fsSLo page-1.png URL`。
   - すでにサーバーにある: `cp` する。
   - どれも使えない: ユーザーに `scp` などでホストへ置いてもらう。
   PDF なら `pdftoppm -r 300 -png score.pdf page`。
   ページ順に並ぶ名前にする（10 ページ以上なら `page-01` のようにゼロ埋め）。

3. **OMR と材料**:
   ```sh
   T=$HOME/audiveris-native/skills/score-transcription/scripts/scoretool.py; $HOME/.cargo/bin/audiveris-native --debug debug --report omr.log -o omr.musicxml page-*.png && cat omr.log && python3 $T crops debug crops page-*.png && python3 $T check omr.musicxml; python3 $T summary omr.musicxml
   ```
   出力が長いときは `summary --measures 1-16` のように分ける。`unknown option --report` で止まるなら CLI が古いので、
   サーバー側の準備の `cargo install` で更新する。

   **LEGATO 2 もサーバーにある**（[legato.md](legato.md) の導入を `~/legato` に済ませた）なら、主の下書きはこちら。
   上の OMR（数十秒）の後に流す。1 段 40 秒ほどかかるので、`exec` は時間切れで返る。`capture` で終わりを待つ:
   ```sh
   S=$HOME/audiveris-native/skills/score-transcription/scripts; $HOME/legato/.venv/bin/python $S/legato_draft.py --repo $HOME/legato --out legato page-*.png && python3 $S/scoretool.py zoom legato/systems crops --score legato/draft.musicxml && python3 $S/scoretool.py check legato/draft.musicxml; python3 $S/scoretool.py diff legato/draft.musicxml omr.musicxml
   ```
   このときは上の `crops` を省く（`zoom` が `crops/` に LEGATO の段の画像を作り、`summary` の段番号と合う）。段ごとの下書きは `legato/systems/NNN.abc` を読む。

4. **画像を見る**: `file_read(path=DIR/crops/page-1.png)`（全体）、`crops/S01.png`、`crops/S01-1-2.png` …
   （1 MiB 以下にする。超えるときは `crops --split 1` で作り直す）。
   - 画像が読めないとき（MCP のクライアントが画像の結果を扱えないなど）で、手元に
     ファイルを扱える環境（Claude Code など）があれば、`base64 -w0 crops/S01.png` の出力を
     手元でデコードして画像として読む。それも無理なら、ユーザーに元画像を会話に直接添付してもらう。

5. **修正**: 最初に `cp omr.musicxml score.musicxml`（LEGATO があれば `cp legato/draft.musicxml score.musicxml`）。直した `<measure>` を `fix.xml` に書いて
   `scoretool.py replace score.musicxml --part P1 --measure 5 fix.xml`。
   - 書き込みは `file_write(path=DIR/fix.xml, text=...)`。
   - 楽譜全体を読まず、`extract` / `summary` の出力で確かめる。

6. **成果物を渡す**: サーバー上のパスを伝える。手元に必要なら `file_read(path=DIR/score.musicxml)` で読む。
