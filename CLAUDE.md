# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 概要
個人用（DB・認証なし）の日本株・米国株分析ツール（Streamlit アプリ）。できることは、アップロードした会社資料の AI 分析と、3年で10倍を狙える銘柄（テンバガー）のスクリーニング。技術スタックは Python / Streamlit / Gemini API（`google-genai` SDK）/ yfinance。画面の文言とプロンプトは日本語。

## コマンド
必ずプロジェクトの仮想環境（`.venv`、Python 3.15）を使う。依存パッケージは `requirements.txt`。
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
# 起動（headless を付けないと、初回のメールアドレス入力で止まり、非対話の実行がブロックされる）
.\.venv\Scripts\streamlit.exe run app.py --server.headless true
# 構文チェック
.\.venv\Scripts\python.exe -m py_compile app.py src/*.py views/*.py
```
テスト一式はない。ページの動作は Streamlit の AppTest で確認する（API キーは不要。yfinance を使うページはネット接続が必要）:
```python
from streamlit.testing.v1 import AppTest
at = AppTest.from_file("views/2_🔍_個別銘柄分析.py", default_timeout=120)
at.session_state["single_ticker"] = "4478"   # ボタンを押す代わりに状態を先に入れておく
at.run(); print([e.value for e in at.exception])
```
API キーの読み込み先は次の順。`.env` の `GEMINI_API_KEY`（`.env.example` 参照）→ `st.secrets` → サイドバーでの入力（`st.session_state["gemini_api_key"]` に保存）。サイドバーで入力したキーは、「このブラウザにキーを保存する」がオンならブラウザの localStorage（`tenbagger.gemini_api_key`）にも保存し、次回は自動で読み込む（`ui._sync_browser_key()`、`st.components.v2` の JS 部品）。チェックを外すか入力欄を空にすると削除する。AppTest では JS が動かないので、この部分はブラウザで確認すること。`GEMINI_MODEL` を設定すると既定のモデルを変えられる（任意）。

## アーキテクチャ
- `app.py` はエントリポイントで、`st.navigation` でメニュー（ホーム／個別銘柄分析／スクリーニング）を作り、`ui.apply_style()` で共通 CSS を当てる。中身は `views/` の各ファイル（ホームは `views/0_🏠_ホーム.py`）。
  - フォルダ名を `pages/` にしないこと。`pages/` があると Streamlit が初期表示の一瞬だけファイル名からメニューを自動で作り、古い名前が見えてしまう。
  - メニューのアイコンは絵文字にする。`:material/…:` は、フォントの読み込み前やブラウザの自動翻訳のときに英単語が文字のまま表示される。
  - ページのファイル名には絵文字が入っており、`app.py` の `st.Page` とホームの `st.page_link` から参照している。ページを追加・改名したら両方を直すこと。
  - どのページも最初に `ui.sidebar()` を呼び、`(api_key, model)` を受け取る。見出しは `ui.page_header()`（`st.set_page_config` は `app.py` だけで呼ぶ）。
  - 見た目はテーマ（`.streamlit/config.toml` の `[theme]`）と `src/ui.py` の `_STYLE` で決まる。`st.html` に変数を埋め込むときは `html.escape` すること。
- `src/market_data.py` — yfinance からのデータ取得。
  - `fetch_raw()` が取得し（プロセス内の dict に1時間キャッシュ）、`compute_metrics()` がフラットな指標 dict にする。
  - 指標 dict は、スコア計算・画面表示・プロンプトのすべてで共通に使う形式。比率は % ではなく小数で持ち、取れない値は `None`。
  - `normalize_ticker()` は東証の4桁コードを `XXXX.T` に変える。市場（`JP`/`US`）は、`.T` が付いているか、通貨が JPY かで判定する。
  - `fetch_many()` はスレッドで並列取得するので、そのスレッドの中から `st.*` を呼ばないこと。
  - `metrics_for_prompt()` は Gemini に渡す用に指標を整形する。
- `src/_ssl_fix.py` — **必ず yfinance より先に import する**（`market_data.py` の先頭で読み込み済み）。
  - プロジェクトのパスに日本語（`デスクトップ`）が含まれるため、curl_cffi（libcurl）が certifi の証明書ファイルを読めず `curl: (77)` で失敗する。
  - 対策として、証明書を ASCII のみのパスにコピーし、`SSL_CERT_FILE` でそこを指す。
- `src/tenbagger.py` — 定量スコアの計算。
  - `FACTORS` に9つの評価項目（キー・表示名・既定の重み）を定義している。
  - `factor_scores()` は指標を項目ごとの 0〜100 点にする。
  - `score()` は `(総合点, 項目別の点, データ網羅率)` を返す。欠損した項目は除き、残りの重みで正規化する。
  - 時価総額の基準は市場ごとに違う（`SIZE_THRESHOLDS`）。
  - 項目を追加するときは、`FACTORS` への追加と `factor_scores()` への分岐の追加だけでよい。重みのスライダー・レーダーチャート・表には自動で反映される。
- `src/gemini_client.py` — Gemini 呼び出しのラッパー。
  - `generate`: 通常の生成。
  - `generate_json`: Pydantic モデルを `response_schema` にして構造化出力を得る。
  - `stream_chat`: 会話履歴（`{role: user|assistant, content}`）を送ってストリームで返す。添付ファイルは最初のユーザーメッセージの先頭に付け、ターンごとに送り直す。
  - PDF はバイト列のまま送る（`INLINE_PDF_LIMIT_BYTES` を超えたら Files API）。それ以外の形式はテキストにして送る。
  - API のエラーはすべて `GeminiError` に包む。
- `src/file_parser.py` — アップロードされたファイルを `ParsedFile`（`kind`: pdf/text/table）に変換する。
  - Excel・CSV は Markdown の表にする（`MAX_TABLE_ROWS` で行数を切る）。
  - CSV・TXT の文字コードは UTF-8 → CP932/Shift-JIS の順に試す。
- `src/prompts.py` — 次のものをまとめている。
  - システムプロンプト
  - 分析モード `ANALYSIS_MODES`（キーがそのまま資料分析ページのラジオボタンになる）
  - AI 定性評価のスキーマ `QualitativeEval`
  - 定性評価を点数にする `ai_score()`
- `src/timing.py` — 買いタイミングスコア（1/3/6/12ヶ月のチャートの指標 → 0〜100点 → 買い候補/様子見/見送り）。
  - `compute_metrics()` の中で計算し、`timing_score`・`timing_verdict`・`rsi` などを指標 dict に入れる。スクリーニングの列や絞り込みはこれを使う。
  - 個別銘柄ページでは「判定する期間」（1/3/6ヶ月）を選べる。`horizon_score()` が `HORIZON_WEIGHTS` の重みで判定する。スクリーニングの列・絞り込みは従来の `FRAME_WEIGHTS`（総合）のまま。
  - 買いタイミングスクリーニング（`views/4_*`）は、ボタンで銘柄リストを取得し、判定期間の `horizon_score()` で抽出する（既定は1ヶ月・90点以上・上昇トレンド中＝200日線の上かつ上向き）。状態のキーは `screen_timing_*`。`recent_scores()` は直近21営業日それぞれの終値時点での点数を出す。
  - 根拠の表示は `basis_rows()`（期間別の点数・重み・寄与・理由）／`basis_summary()`（表の1セル用）と、`ui.render_timing_basis()` で共通化している。
  - 期間ごとの点数を重み付き平均したあと、上限を設ける2つのルールがある。長期の下落トレンドは39点まで、短期の過熱は69点まで。重みや基準を変えたら、作ったパターン（押し目・過熱・下落・もみ合い）の点数の順位が崩れていないか確認すること。
- 候補銘柄の最終スコアは「定量スコア × 0.6 + AI スコア × 0.4」。計算はページ2とページ3で行っている。
- 状態は `st.session_state` にだけ保持する。キーの接頭辞は `doc_*`・`single_*`・`screen_*`。
- スクリーニング対象の銘柄リストは `data/universe_jp.csv` と `data/universe_us.csv`。
  - 列は `ticker,name,sector`。`#` で始まる行はコメント。
  - 日本株は4桁コードだけで書いてよい。
  - 取得に失敗した銘柄は飛ばし、画面に一覧で表示する。

## 注意
- インストール済みのライブラリは、古いドキュメントが想定するより新しい（streamlit 1.68、google-genai 3.x、yfinance 1.x、pandas 3.x）。非推奨の `use_container_width` ではなく `width="stretch"` を使う。
- API キーは `AIza…`（39文字）とは限らない。新形式（`AQ.` で始まり途中に `.` を含む）もあるため、`config.clean_api_key()` で形式や長さを決めつけないこと。
- gemini-2.5 以前のモデルは新規ユーザーには提供終了（404）。既定モデルは `config.pick_default_model()` が API の一覧から選ぶ。
- 「投資助言ではない」旨の免責表示（`config.DISCLAIMER`）は必ず画面に出す。
