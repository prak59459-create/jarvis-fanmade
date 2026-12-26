# jarvis-fanmade

話しかけると RAM に常駐する軽いしくみがすぐに返事をし、その裏で GPU の大きなモデルが本格的な答えを作る、Windows 用の音声アシスタントです。

ふだんはすべてパソコンの中だけで動きます。API キーを登録すると、天気やニュースを Web で調べたり、手元のモデルで足りないときにクラウドの AI に聞いたりもできます。

今あるのは Phase 2 までです。何を作り、なぜそう決めたかは [docs/phase1.md](docs/phase1.md)（会話と声）と [docs/phase2.md](docs/phase2.md)（AI の使い分け）にあります。

## 必要なもの

- Windows 10（22H2 以降）か 11 の 64 ビット版
- NVIDIA の GPU（VRAM 10 GB 以上、ドライバ 551.61 以降）。8 GB なら、`config.toml` の `[expert]` で `model = "qwen3.5:9b"` にします。GPU がなくても動きますが、本格的な答えが遅くなります。
- RAM 16 GB 以上、ディスクの空き 20 GB
- マイクとスピーカー（なければ文字だけで使えます）
- クラウドの AI を使うなら、そのサービスの API キー（無料で作れます）

## セットアップ

1. このリポジトリをダウンロードして展開し、`setup.bat` の入っているフォルダを `C:\jarvis` のような短い場所に置きます。
2. `setup.bat` をダブルクリックします。「Windows によって PC が保護されました」と出たら、「詳細情報」→「実行」を選びます。

足りないものだけを、それぞれの公式の配布元から入れます。途中で止まっても、もう一度実行すれば続きから進みます。新しい版に入れ替えたときも、もう一度実行してください。

| 入るもの | 役割 | ダウンロード |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) と Python 3.13 | プログラムの実行 | 約 0.1 GB |
| [Ollama](https://ollama.com/) | AI モデルの実行 | 約 2.1 GB |
| sarashina2.2-0.5b | 即答用のモデル（CPU・RAM） | 約 0.5 GB |
| Gemma 4 12B | 本格処理用のモデル（GPU） | 約 7.2 GB |
| ReazonSpeech k2 v2、Silero VAD | 音声認識、声の検出 | 約 0.2 GB |
| [VOICEVOX エンジン](https://github.com/VOICEVOX/voicevox_engine) | 音声合成（CPU 版）。VOICEVOX が入っていればそれを使います。 | 約 2.0 GB |

## 使い方

`jarvis.bat` をダブルクリックします。「起動しました。」と聞こえたら話しかけてください。

| すること | 方法 |
|---|---|
| 話しかける | そのまま話す。または文字を入力して Enter |
| 話しているのを止める | 何も入力せずに Enter |
| 作業も止める | 「ストップ」と言う。または `/stop` |
| もう一度聞く | 「もう一度言って」 |
| マイクのオン・オフ | 何も入力せずに Enter。「おやすみ」でもオフになります。 |
| 終了 | `/quit` か Ctrl+C |

- JARVIS が話している間、マイクは聞いていません（自分の声に反応しないようにするためです）。
- 1 分間会話がないとマイクはオフになります。
- 天気、ニュース、値段など今の情報は、Groq の API キーがあれば Web で調べて答えます。
- 予定やメールの確認、家電やパソコンの操作はまだできません。頼むと、できないと答えます。

文字だけで使うときは `jarvis.bat --text` です。

## クラウドの AI

使わないなら、この章は飛ばせます。まず Groq だけ登録するのがおすすめです。無料で、Web 検索もできます。

コマンドプロンプトで `setup.bat` のあるフォルダに移動して実行し、表示されるページで作った API キーを右クリックで貼り付けて Enter を押します（画面には出ません）。キーは Windows の資格情報マネージャーに入ります。

```bat
jarvis.bat key groq
```

| サービス | できること | 送った内容 |
|---|---|---|
| Groq（`groq`） | 速い答え、Web 検索 | 不具合や不正利用の調査以外では保存されません（初期設定）。 |
| Gemini（`gemini`） | 答え | 無料枠では Google の製品の改善に使われ、人が読むこともあります。個人的な内容は送らないでください。18 歳以上が対象です。 |
| OpenRouter（`openrouter`） | いろいろな会社の無料モデルの答え | 内容を集めない提供元だけを使います。 |

登録したキーは `jarvis.bat key` で確かめ、`jarvis.bat key groq --delete` で消せます。

### 外に送るもの

- Web で調べるときは、質問の文だけを確認なしに送ります。「それはいつまで」のような続きの質問では、直前の会話も送ります。前に同じサービスに送った会話も一緒に送ります。
- それ以外は、「グロックに聞いてもよろしいですか。」と確認してから送ります。「はい」と答えなければ送りません。
- 名指しで頼んだときは、確認せずに会話の内容を送ります。

毎回の確認をやめるには `config.toml` の `[cloud]` で `use = "auto"`、クラウドをまったく使わないなら `use = "off"` にします。

### 答える AI を選ぶ

| 言い方 | 答えるのは |
|---|---|
| 「ジェミニに聞いて、空はなぜ青いの」「グロックで俳句を作って」「ジェミニはどう思う」 | その AI |
| 「調べて」「ジェミニに聞いて」だけ | 直前の質問を、Web や、その AI で |
| 「みんなに聞いて、朝型と夜型はどっちがいい」 | 使える AI 全部。答えを一つにまとめます。 |
| 「今日の天気を調べて、あと俳句を一句」 | Web と手元のモデルが同時に |
| 「ローカルで答えて、…」 | 手元のモデルだけ |
| 「これからはグロックで答えて」「ローカルに戻して」「おまかせに戻して」 | 次に変えるまでずっと |
| 「クラウドは使わないで」「これからは確認しないで」 | 終了するまでの間、使わない、確認しない |

画面では `/model` で今の AI を見て、`/model groq` や `/model qwen3.5:9b` のように切り替えられます。`/usage` で使った回数と料金が分かります。

お金がかかるのは、`monthly_dollars` に上限を書いて OpenRouter の有料モデルや検索を使ったときだけです。初期値は 0 です。

## 設定

`setup.bat` が作る `config.toml` をメモ帳などで開いて変えます。声、話す速さ、モデル、クラウドの AI の使い方、マイクの機器などを選べます。前の版で作った `config.toml` に `[cloud]` を足すときは、`config.example.toml` から写してください。項目の説明は `config.example.toml` にもあります。

画像生成などで VRAM を空けたいときは `[expert]` の `keep_loaded = false` を使います。

## 確認手順

コマンドプロンプトで `setup.bat` のあるフォルダに移動して実行します。

1. そろっているか調べる。すべて `[OK]` なら使えます。

   ```bat
   jarvis.bat doctor
   ```

2. 速さとメモリ使用量を測る（2 分ほど）。結果は `data\bench` にも残ります。

   ```bat
   jarvis.bat bench
   ```

3. 本格処理用のモデルを選ぶ。3 つの候補（合わせて約 20 GB）をダウンロードし、同じ問題を解かせて、このパソコンに合うものをすすめます。使わないものは `ollama rm qwen3.5:9b` のように消せます。

   ```bat
   jarvis.bat compare --download
   ```

4. 1 時間動かし続けて、メモリが増え続けないか測る。「後半」の増加が 0 に近ければ正常です。

   ```bat
   jarvis.bat bench --soak 60
   ```

## うまくいかないとき

| 症状 | すること |
|---|---|
| 何か足りないと言われる | `setup.bat` をもう一度実行する |
| 声を拾わない、雑音に反応する | `config.toml` の `[mic]` で `sensitivity` を上げる、下げる |
| 話の途中で返事が始まる | `[mic]` の `end_silence` を 0.8 くらいにする |
| 別のマイクやスピーカーを使いたい | `[mic]` と `[voice]` の `device` に名前の一部を書く |
| 本格的な答えが遅い | `jarvis.bat compare` で合うモデルを選ぶ。GPU に収まるものがなければ、`[expert]` の `context` を小さくするか、`[cloud]` の `first = "groq"` でクラウドを先に使う |
| 天気などを調べてくれない | `jarvis.bat key groq` で API キーを登録する |
| クラウドの AI が答えない | `jarvis.bat doctor` でキーを確かめる。無料枠は、使いすぎや混雑で一時的に断られることがあります |
| それ以外 | `data\logs\jarvis.log` に記録があります |

## ファイル構成

```text
jarvis-fanmade/
├─ setup.bat / setup.ps1    必要なものを入れる
├─ jarvis.bat               起動
├─ config.example.toml      設定の見本
├─ docs/                    Phase ごとの範囲と、そう決めた理由
├─ src/jarvis/
│  ├─ __main__.py           コマンドの入り口
│  ├─ app.py                起動から終了まで
│  ├─ team.py               手元のモデルとクラウドの AI をそろえる
│  ├─ console.py            画面と文字入力
│  ├─ config.py             設定の読み込み
│  ├─ core/                 会話の中心（音声にも画面にも依存しない）
│  │  ├─ core.py            誰が答えるかを決め、返事と答えを届ける
│  │  ├─ router.py          依頼の種類、名指し、切り替えの見分け
│  │  ├─ instant.py         定型の返事と、受付の返事
│  │  ├─ quick.py           即答用モデル
│  │  ├─ expert.py          本格処理用モデル
│  │  ├─ pool.py            クラウドの AI の選び方と、失敗したときの順番
│  │  ├─ prompts.py         AI への指示文
│  │  ├─ tasks.py           裏で進む作業
│  │  ├─ conversation.py    会話の短期記憶
│  │  ├─ events.py          状態と発言の通知（画面はこれを受け取るだけ）
│  │  ├─ model.py / ollama.py / cloud.py   モデルとの通信
│  │  ├─ usage.py           クラウドを使った回数と料金の記録
│  │  └─ text.py            文の区切り、読み上げ用の整形
│  ├─ voice/                音声
│  │  ├─ audio.py           マイクとスピーカー
│  │  ├─ vad.py             話し始めと話し終わりの検出
│  │  ├─ stt.py             音声認識
│  │  ├─ listener.py        マイクの音を発言にする
│  │  ├─ tts.py             音声合成（VOICEVOX）
│  │  └─ speaker.py         読み上げの順番と中断
│  ├─ services.py           Ollama と VOICEVOX の自動起動
│  ├─ install.py / downloads.py   setup の中身
│  ├─ doctor.py             doctor の中身
│  ├─ register.py / keys.py  API キーの登録と保管
│  └─ bench.py / compare.py / measure.py / system.py   測定と比較
├─ tests/                   自動テスト
├─ e2e/                     本物のモデルと音声機器で会話するテスト
└─ .github/workflows/       GitHub での自動テストと、Windows への導入テスト
```

## 開発

```bash
uv sync
uv run ruff check . && uv run ruff format --check . && uv run mypy && uv run pytest
```

## 使っているもの

| もの | ライセンス |
|---|---|
| [sarashina2.2-0.5b-instruct-v0.1](https://huggingface.co/sbintuitions/sarashina2.2-0.5b-instruct-v0.1) | MIT |
| [Gemma 4 12B](https://ollama.com/library/gemma4) | Apache-2.0 |
| [ReazonSpeech k2 v2](https://huggingface.co/reazon-research/reazonspeech-k2-v2) | Apache-2.0 |
| [Silero VAD](https://github.com/snakers4/silero-vad) | MIT |
| [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Apache-2.0 |
| [VOICEVOX](https://voicevox.hiroshiba.jp/) | [利用規約](https://voicevox.hiroshiba.jp/term/) |

声は「VOICEVOX:青山龍星」です。録音などを公開するときは、このクレジットを付けてください。
