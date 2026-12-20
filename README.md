# trs

TRS (テスト要求仕様) — 人が所有する振る舞い仕様を検査し、実装がその仕様に沿っているかを確かめるツール。

- **設計の検査** (`trs check`, `trs matrix`): 仕様そのものに未定義・重複・空虚な AC・規則違反・不変条件違反・到達しない witness がないか。具体例が成り立ち、誤答が拒否されるか。`trs conform` が状態を持つ流れを再生できるか (下の「ステップと action の対応」)
- **仕様の押さえ具合** (`trs mutate`): AC の答え・条件・状態の更新を 1 か所ずつ変えて、どの検査も気づかない部分を報告する (下の「仕様のミューテーション」)
- **適合の検査** (`trs conform`, `trs replay`): 実装が仕様どおりに振る舞うか (下の「実装との照合」) — 決定事項は [`docs/adr/`](docs/adr/)
- **保証の範囲** (`trs report`): `check` と `conform` の結果を、仕様で確かめたこと・実装と照合したこと・前提・対象外の 4 つに分けて示す (下の「結果の報告」)
- **アダプタを書く手がかり** (`trs adapter describe`, `trs adapter init`): 仕様ごとのやり取りの型 (JSON Schema) と、型付きの Python の雛形

## はじめ方

```sh
nix run github:LITl-l/trs -- check specs/PBI-123/Settings.qnt
nix run github:LITl-l/trs -- matrix specs/PBI-123/Settings.qnt
```

終了コード: `0` 指摘なし / `1` 指摘あり / `2` 仕様か道具のエラー。

## 仕様の規約

trs は Quint のモジュールを、次の名前で読む。

| 名前 | 役割 |
|---|---|
| `type Input` | 因子のレコード。各欄は sum type (水準) か整数 |
| `ALL_INPUTS: Set[Input]` | 検査する入力の全体 |
| `ACS: Set[AC]` / `acId(ac)` | 受け入れ基準と、その ID |
| `pre(ac, i)` / `post(ac, i)` | AC の事前条件と事後条件。`match ac { ... }` で書く |
| `pure val` + docstring `@rule R-xx` | 静的な規則 (真であること) |
| `Inv_*` | 不変条件 (`quint verify` で成り立つこと) |
| `Witness_*` | AC の到達可能性 (`not(Witness_*)` に反例があること) |
| `run Example_*` | 具体例: action の呼び出しを `then` でつないだ手順と、その答え (`.expect(...)`)。`check` で仕様に照らし、`conform` で毎回実装に流す |
| `run Twin_*` | 誤答: 手順と、わざと誤った答え。仕様が `expect` で拒否すること |
| docstring `@coverage all` (因子の型) | 網羅のためだけに置く因子。`trs matrix` の警告を止める |
| `decide(i: Input)` | 状態を持たない振る舞いのオラクル (`trs conform` が全入力で評価する) |
| docstring `@observe` (`var`) | `trs conform` が実装の観測と比べる状態変数 |

例: [`tests/fixtures/Settings.qnt`](tests/fixtures/Settings.qnt)

どのモジュールにも `init` と `step` が要る (無いと `quint compile` が QNT404 で失敗する)。決定表だけの仕様には、中身のない定義を置く。

```quint
action init = true
action step = true
```

`acId` は `str` を返す。`@rule` の docstring は規則 ID から始める (`/// @rule R-01 ...`)。

`Inv_*` と `Witness_*` の検査の前に、trs は 2 つの不変条件を流し、結果が意味を持つことを確かめる ([ADR 0013](docs/adr/0013-check-canaries.md))。

- `false` が違反になること (canary)。成り立てば、検査器が不変条件を評価していないので終了コード 2。`init` に状態が 1 つもなければ `[deadlock] init` を報告する (どの `Inv_*` も調べる状態がないまま成り立つため)。
- `true` が成り立つこと。`--max-steps` の長さの経路が 1 本もなければ (すべての経路が途中で止まれば) `[deadlock] step: no path takes 10 steps: every one stops after 3, ...` を報告し、`Inv_*` と `Witness_*` の指摘の「N ステップ以内」を実際に調べた長さにする。終わりのある流れなら、`--max-steps` を短くするか、終わった状態で足踏みする遷移を `step` に足す。

### 具体例と誤答 (`run Example_*` / `run Twin_*`)

乱択のトレースは、手順の順序に依存する経路をめったに通らない (検証用プロジェクトでは、取り消した枠を再予約できないバグを 20 本のうち 1 本でしか見つけなかった)。人が決めた手順は、具体例として仕様に書く ([ADR 0014](docs/adr/0014-examples-and-twins.md))。

```quint
/// UC-01/AC-代替準正常-001 通信の失敗のあと再保存すると、保存される
run Example_RetrySaves =
  initWith(Editor, Change).then(edit).then(save).then(respond(NetFail)).then(retry).then(respond(NetOk))
    .expect(saved and ui == Done)
/// 誤答: 閲覧者でも保存される (R-01)
run Twin_ViewerSaves = initWith(Viewer, Change).then(edit).then(save).then(respond(NetOk)).expect(saved)
```

- 手順は、モジュールの action の呼び出しを `then` でつなぐ。引数は定数にする。`init` や `step` のように自分で値を選ぶ (`nondet` を含む) action は呼べないので、値を引数で受け取る action (`initWith`) を呼ぶ。
- `Example_*` は、最後の呼び出しを `.fail()` で包んでよい (その action は実行できない、という例)。`Twin_*` は、最後を `.expect(誤った答え)` にする。
- `trs check` (Apalache なし、`--no-verify` でも行う):
  - `[example] Example_X: step 2 save is not enabled` / `its expect does not hold after 6 steps`
  - `[twin] Twin_X: the spec accepts this wrong answer` — 仕様がその答えを決めていない
  - `[twin] Twin_X: step 2 save is not enabled: ...` — `expect` の前で止まる誤答は、拒否したことにならない
- `trs conform`: `Example_*` の手順を、生成したトレースのあとに毎回アダプタへ送り、ステップごとに比べる (決定性の確認と縮小も同じ)。action の名前は、Quint がトレースに記録する名前で送る (`initWith(Editor, Change)` は `init` として届く)。

### 仕様のミューテーション (`trs mutate`)

検査が仕様のどこを押さえているかを見る ([ADR 0015](docs/adr/0015-spec-mutation.md))。仕様を 1 か所だけ変えたミュータントを作り、`trs check` が新しい指摘を出すか (killed) 出さないか (survivor) を調べる。

```sh
trs mutate specs/PBI-123/Settings.qnt            # 静的な検査と具体例で調べる
trs mutate specs/PBI-123/Settings.qnt --verify   # survivor を Inv_* と Witness_* でも調べる (遅い)
```

```
mutants: 18
killed: 15 (by example 11, overlap 4, rule 1, twin 4)
survived: 3 (no static checks and examples noticed)
  [survivor] line 74 post ViewerDenied: Rejected -> KeptWithError
  [survivor] line 146 respond: hadError' = hadError instead of `true`
  [survivor] line 147 respond: ui' = ui instead of `Denied`
```

- 変えるのは 3 種類: `post` の答え (ほかの構成子へ)、`pre` の条件 (`and` の 1 つを除く)、`action` の更新 (`x' = 式` を `x' = x` へ。`init` と、`init` が呼ぶ action は除く)。`decide`、規則、`Inv_*` などの検査の側は変えない。
- survivor は、その部分が変わっても気づく検査がない、ということである。具体例・誤答・規則・不変条件を足す場所の候補になる。わざと決めていない部分なら、そのままでよい。
- 報告なので、survivor があっても終了コードは `0` (仕様か道具のエラーは `2`)。`quint compile` が通らないミュータントは数えるが調べない。

## 結果の報告 (`trs report`)

`check` と `conform` が何を確かめ、何を前提にし、何を見ていないかを、1 つの Markdown にまとめる ([ADR 0016](docs/adr/0016-report.md))。

```sh
trs check   spec/Settings.qnt --json check.json
trs conform spec/Settings.qnt --adapter "python3 adapter.py" --json conform.json
trs report  spec/Settings.qnt --check check.json --conform conform.json
```

| 区分 | 中身 (例) |
|---|---|
| Findings | 両方の指摘。指摘のある項目は、下の 2 つに載せない |
| Checked on the spec (`trs check`) | 決定表の漏れ・重なりがないこと、成り立つ規則、N ステップ以内で成り立つ `Inv_*`、届く `Witness_*`、成り立つ具体例、拒否される誤答 |
| Compared with the implementation (`trs conform`) | 実装が全入力で `decide` と同じ答えを返すこと、比べた実行の数と観測した変数、送ったステップの数、実装で成り立った `Witness_*` |
| Assumed | 入力は `ALL_INPUTS` のもの (その docstring も載せる)、`Inv_*` は N ステップまで、流れは乱択のトレースと具体例だけ、アダプタの写像は正しい、など |
| Not covered | `@observe` のない状態変数、どのステップも通らなかった引数つきの action、`--no-verify` で飛ばした `Inv_*` / `Witness_*`、記録のない側 (実装や仕様) |

- `--json FILE` は、`check` / `conform` のふだんの出力と終了コードを変えずに、調べたことと指摘を書く。
- 記録には仕様の SHA-256 が入る。仕様を変えたあとの記録は読まない (終了コード 2)。
- `report` は報告なので終了コード `0`。片方の記録だけでもよい (ないほうは Not covered に載る)。

## オプション

| オプション | 対象 | 意味 |
|---|---|---|
| `--main NAME` | `check` / `matrix` / `conform` / `replay` / `mutate` / `report` / `adapter describe` / `adapter init` | 読むモジュール。既定はファイル名の stem。仕様内に存在する名前でなければならない (無ければ終了コード 2) |
| `--max-steps N` | `check` / `conform` / `mutate` | `check` と `mutate --verify`: `Inv_*` と `Witness_*` は N ステップまでしか検査しない (既定 10)。それより深い違反や到達は見えない。`conform`: 1 トレースの最大ステップ数 (既定 10) |
| `--no-verify` | `check` | Apalache を使う検査 (`Inv_*` / `Witness_*`) を飛ばす |
| `--verify` | `mutate` | survivor を `Inv_*` と `Witness_*` でも調べる (Apalache。1 つずつ) |
| `--jobs N` | `mutate` | 同時に調べるミュータントの数 (既定 4) |
| `--json FILE` | `check` / `conform` | 調べたことと指摘を `trs report` 用に書く |
| `--max-refs N` | `matrix` | 1 行が参照する列がこの数を超えると警告する (既定 4) |

## 実装との照合 (`trs conform`)

```sh
trs conform spec/Settings.qnt --adapter "python3 adapter.py" --record out/
trs replay  spec/Settings.qnt out/mismatch-1.itf.json --adapter "python3 adapter.py"
```

- **状態を持たない振る舞い:** `decide(i)` と `ALL_INPUTS` があれば、全入力をアダプタに `case` として送り、`decide` の値と比べる。
- **状態を持つ流れ:** `/// @observe` を付けた `var` があれば、`quint run --mbt` でトレースを生成する。各ステップをアダプタに `step` として送り、ステップごとに観測を比べる。
  - 不一致は、モデルが受け付け、かつ不一致のままのステップ列まで縮める。どの 1 ステップを除いても一致するか、モデルが受け付けなくなる長さで止まる (先頭のステップは残す)。
  - `--record` を付けると、縮めたものを ITF で保存する。`trs replay` で再生できる。保存先ディレクトリの `mismatch-N.itf.json` は上書きされる。
  - **到達の確認:** `Witness_*` ごとに、それが成り立った状態を含むトレースの数を `coverage: Witness_X 3/20 traces` と表示する (具体例も 1 本として数える)。乱択のトレースがその経路を一度も通らなければ、一致はその経路について何も示さないからである。
  - **到達するトレースの探索:** 0 本の `Witness_*` があれば、モデルだけで `quint run --mbt --invariant 'not(Witness_X)'` を走らせ、それが成り立つ状態で終わるトレースを探す (`--search-samples` 回まで。アダプタは呼ばない)。見つかったトレースは、ほかのトレースと同じく決定性を確かめ、比べ、縮める。数に入れるのは、モデルで再生して `Witness_X` が成り立ったときだけで、Quint の報告は信用しない。
    - 見つかれば `search: Witness_X reached by a 7-step trace, compared as search-Witness_X.itf.json` と表示する。
    - 見つからなければ `search: Witness_X not reached in 10000 model samples` と表示し、`unexercised` として報告する (終了コード 1)。`--max-steps` か `--search-samples` を増やす。
    - 見つかったトレースが非決定性で比べられなかったときも、`unexercised` のままにする。
    - トレースは乱択で探すので、到達できる経路でも見つからないことがある。探したトレースは縮めないので、余分なステップを含むことがある。
  - 状態を持たない入力には、この確認はない。全入力を流すので、通らない入力がない。
- **具体例:** 仕様に `run Example_*` があれば、生成したトレースのあとにその手順も比べる (`examples: Example_X (compared after the generated traces)`)。乱択に頼らず、人が決めた手順を毎回流す (上の「具体例と誤答」)。
- **決定性の確認:** アダプタには同じことを 2 回尋ねる。状態を持たない入力は 2 回目を逆の順で送る。トレースは `reset` を挟んで 2 回再生する。観測が違えば `nondeterministic` として報告する (終了コード 1)。そのトレースは縮めない。
- `seed:` が最初に表示される。`--seed` に渡すと、同じトレースを再現できる。
- 終了コード: 0 = 一致、1 = 不一致・非決定性・通らない witness のどれかあり、2 = ツール・入力・アダプタのエラー。

| オプション | 意味 |
|---|---|
| `--main NAME` | モジュール名。既定はファイル名の stem |
| `--adapter CMD` | アダプタを起動するコマンド (シェルと同じ規則で分割する) |
| `--traces N` | 生成するトレースの数 (既定 20) |
| `--max-steps N` | 1 トレースの最大ステップ数 (既定 10) |
| `--seed N` | トレース生成の seed (既定は乱数)。探索にも同じ値を使う |
| `--search-samples N` | 到達しなかった `Witness_*` 1 つあたり、モデルを走らせる回数の上限 (既定 10000)。`0` で探索しない |
| `--record DIR` | 縮めた不一致の保存先 |
| `--adapter-timeout S` | アダプタの応答を待つ秒数 (既定 10)。超えるとアダプタのエラー (終了コード 2)。conform / replay |
| `--no-sandbox` | アダプタを bubblewrap なしで起動する (conform / replay) |

### サンドボックス

Linux では、アダプタを bubblewrap の中で起動する (`sandbox: bubblewrap` と表示する)。アダプタからは次のものが見えない。

- 仕様のディレクトリ以下にある `*.qnt` と `*.itf.json` (中身が空に見える)
- 生成したトレースの一時ディレクトリと `--record` の保存先
- `trs replay` で再生するトレース
- trs 自身のプロセス (PID 名前空間を分ける)

ネットワークとその他のファイルは見える。アダプタが自分のコードや、テスト対象のサーバーを使えるようにするためである。これは、実行時に期待値を読むアダプタへの対策である。仕様を見て書いたアダプタが値を埋め込む手口は、実装のミューテーションテストで見つける。

既知の抜け道がある。`.git` や `.jj` の中のオブジェクト、Nix ストアにあるリポジトリの複製、WSL の `/mnt/wslg/distro` のような同じファイルシステムの別のマウントは隠さない。実行時に期待値を読むアダプタを防ぐもので、セキュリティ境界ではない。

- macOS ではサンドボックスなしで実行し、`sandbox: off (bubblewrap is Linux-only)` と表示する。
- Linux で `bwrap` が見つからなければ、終了コード 2 で止まる。`--no-sandbox` を付けると、サンドボックスなしで実行する。
- Ubuntu 24.04 以降は、非特権のユーザー名前空間を AppArmor が制限している。bubblewrap を使うには `sudo sysctl -w kernel.apparmor_restrict_unprivileged_userns=0` が要る。bubblewrap が名前空間を作れないと、終了コード 2 で止まる。`--no-sandbox` を付けると、サンドボックスなしで実行する。

### ステップと action の対応

トレースの各ステップは、`mbt::actionTaken` (action 名) と、そのステップで選ばれた `nondet` の値の組である。モデルでの再生には、次の action を呼ぶ。

- action 自身の引数名が、選ばれた `nondet` の名前と一致すれば、その action。
- そうでなければ、引数名が選ばれた `nondet` の名前とちょうど一致する、ただ 1 つの action。例: `init` の `nondet r`, `nondet o` に対して `initWith(r, o)`。

`trs check` は、この規則で再生できるかを、アダプタなしで確かめる。`quint run --mbt` でトレースを 20 本 (seed 0、`--max-steps` まで) 生成し、各ステップを上の規則でモデルに再生して、すべての状態変数をトレースの状態と比べる。`--no-verify` を付けても行う (Apalache を使わない)。

| 指摘 | 意味 | 直し方 |
|---|---|---|
| `unobserved` | 状態変数があるのに、`@observe` を付けたものが 1 つもない。`conform` は状態を持つ流れを比べない | 比べる状態変数に `/// @observe` を付ける |
| `unreplayable` (`cannot replay`) | 選ばれた `nondet` の名前と引数名が一致する action がない、または 1 つに決まらない | `nondet` の名前を、渡す先の action の引数名に揃える |
| `unreplayable` (`not a named action`) | `step` の分岐が、名前のある action ではなく、その場に書いた式になっている | 分岐を名前のある action に切り出す |
| `unreplayable` (`leaves ...`) | 再生した action が、Quint の生成した状態と違う状態に至る。例: `init` が選んだ値を変えてから `initWith` に渡している | 選んだ値をそのまま渡す。変換は呼ばれる action の中で行う |
| `unreplayable` (`rejects`) | 再生した action を、Quint の生成した状態でモデルが受け付けない | 同上 |

どれも、`conform` ではツールのエラー (終了コード 2) か、実装のせいではない `mismatch` になるものである。同じ action と `nondet` の名前の組については、最初の 1 件だけを報告する。

### アダプタのプロトコル

標準入出力で、JSON を 1 行ずつやり取りする。アダプタに期待値が送られることはない。

| trs → アダプタ | アダプタ → trs |
|---|---|
| `{"type": "reset"}` | 任意の JSON オブジェクト (例: `{}`) |
| `{"type": "step", "action": "init", "args": {"r": "Admin", "o": "Change"}}` | `{"observation": {"ui": "Editing", "draft": "Empty", "saved": false}}` |
| `{"type": "case", "input": {"role": "Viewer", "op": "Add", "net": "NetOk"}}` | `{"observation": "Rejected"}` |
| (どの要求にも) | `{"error": "..."}` (ツールのエラーとして扱う) |

値の JSON 表現:

- payload のない variant は、タグの文字列 (`"Admin"`)。payload のある variant は `{"tag": ..., "value": ...}`。
- レコードはオブジェクト、タプルとリストは配列。
- 集合は配列。マップは `[k, v]` の配列。どちらも並び順は問わない (trs が型を見て並べ替えてから比べる)。集合の要素とマップのキーは重複させない (形の誤りになる)。
- `observation` は、`@observe` を付けた状態変数を、名前をキーとするオブジェクトにしたもの。`case` では `decide` の戻り値。

#### 観測の形の検査

trs は、比べる前に `observation` の JSON の形を、仕様の型 (`@observe` の状態変数の型、`decide` の戻り値の型) と照らす ([ADR 0011](docs/adr/0011-adapter-scaffold-and-observation-types.md))。

- **形の誤りは、アダプタのエラーとして終了コード 2 で止める。** bool の代わりの `0`、整数の代わりの `1.0`、足りない欄や余分な欄、長さの違うタプル、payload の有無の誤りなど。どこが誤っているかを道筋で示す。

  ```
  trs: t0 step 1 init: observation.saved: expected bool, got 0
  ```

- **仕様にないタグは、形の誤りでなく `mismatch` にする。** 実装がモデルにない状態に入ったとき、アダプタはその状態を表す文字列をタグとしてそのまま返せばよい。指摘には、どの値がモデルにないかを添える。

  ```
  [mismatch] t0 step 3 save: model {...} != observed {...} (shrunk from 3 steps) (observation.ui = "Loading" is not one of Editing | Saving | ErrorShown | Done | Denied: the implementation reached a state the model lacks, or the adapter maps a state to the wrong tag)
  ```

例: [`tests/adapters/settings.py`](tests/adapters/settings.py)

#### 仕様ごとの型 (`trs adapter describe`)

```sh
trs adapter describe spec/Settings.qnt > protocol.schema.json
```

その仕様とのやり取りの形を、JSON Schema (2020-12) で標準出力に書く ([ADR 0011](docs/adr/0011-adapter-scaffold-and-observation-types.md))。何も検査しない。アダプタを書くときの手がかりにし、各言語の JSON Schema の検証器でアダプタ自身のテストにも使う。

- `$defs` に、要求 (`request`。その中に `reset` / `step` / `case`) と応答 (`resetReply` / `stepReply` / `caseReply` / `errorReply`) を置く。
- `step` は、`action` と `args` の組ごとに 1 つ。組は、`quint run --mbt` で生成したトレース (`--traces` 本、`--seed`、`--max-steps` まで) に現れたものである。`action` は Quint の記録した名前なので、モデルの action の名前と違うことがある (例: `initWith(r, o)` で再生するステップは `init` として届く)。そのときは `description` に再生する action を書く。
- 引数を持つ action のうち、どのステップの再生にも使われなかったものは、`not seen in the generated traces` と注記して足す。Quint がそのステップを別の名前で記録することがあるので、名前は確かでない。
- sum 型は、仕様のタグだけを列挙する。仕様にないタグを観測として返すと、trs は `mismatch` として報告するが、このスキーマには合わない。
- `x-trs-protocol` は、このプロトコルの版 (semver) である。今は `1.0.0`。
- 既定の seed は 0 なので、同じ仕様からは同じ出力になる。
- `@observe` を付けた状態変数がなければ `step` を、`decide` と `ALL_INPUTS` がなければ `case` を出さない。どちらもなければ終了コード 2。

| オプション | 意味 |
|---|---|
| `--main NAME` | モジュール名。既定はファイル名の stem |
| `--traces N` | action を集めるために生成するトレースの数 (既定 20) |
| `--max-steps N` | 1 トレースの最大ステップ数 (既定 10) |
| `--seed N` | トレース生成の seed (既定 0) |

#### 型付きの雛形 (`trs adapter init`)

```sh
trs adapter init spec/Settings.qnt -o adapter.py
ty check adapter.py
```

その仕様のアダプタの雛形を、型付きの Python (3.11 以上、標準ライブラリだけ) で書き出す ([ADR 0011](docs/adr/0011-adapter-scaffold-and-observation-types.md))。雛形は一度だけ生成し、その後は利用者のものとする。既存のファイルは上書きしない (`--force` で上書き、`-o -` で標準出力)。`tests/fixtures/Settings.qnt` から生成したものが [`examples/adapter/settings.py`](examples/adapter/settings.py) にある。

ファイルは上から次の順に並ぶ。埋めるのは 2〜4 で、5 は編集しなくてよい。

1. **仕様の型。** sum 型は `Literal` (payload のある値は `tag` と `value` の `TypedDict`)、レコードと `Observation` は `TypedDict`、集合とリストは `list`、マップは `list[tuple[K, V]]`。
2. **抽象 → 具体** (`concrete_<型>`): アダプタが受け取る sum 型ごとに、値ごとの `match` と最後の `assert_never`。人がレビューする部分。
3. **具体 → 抽象**: アダプタが返す sum 型ごとに置く。payload のない sum 型は、値ごとの条件 `means_<型>(v, state)` (値ごとの `match` と `assert_never`) を書けば、`<型>_of(state)` が当てはまるただ 1 つの値を返す。どれにも当てはまらなければ `Unmapped` を返し、trs はそれを仕様にないタグとして `mismatch` にする。2 つ以上当てはまればアダプタのエラーになる。payload のある sum 型は、`<型>_of` を直接書く。
4. **実装**: `reset`、Quint が記録する action ごとの `do_<action>` (引数はすでに仕様の型)、`observe`、`case`。`case` の前に `reset` は来ないので、`case` は入力の表す状態を自分で作る。
5. **プロトコル**: JSON Lines の読み書き、受け取った値の検査 (`parse_<型>`。仕様の形でなければアダプタのエラー)、`step` の action による振り分け。

埋める前に動かすと、最初に届いた箇所の `NotImplementedError` がアダプタのエラーになり、`conform` は終了コード 2 で止まる。

`ty check` は、次の誤りを実行前に見つける。

- 対応の抜け (`match` に値の分岐がなく、`assert_never` に届く)
- 観測の欄の型の誤り (`"saved": 0`)
- 仕様にないタグ (`"ui": "Loading"`。仕様にない状態を返すときは `Unmapped("loading")`)

仕様が変わっても雛形は作り直さない。食い違いは、`conform` の形の検査 (終了コード 2) と `ty check` が見つける。オプションの `--main` / `--traces` / `--max-steps` / `--seed` は `describe` と同じ。

## CI

[`examples/ci/github-actions.yml`](examples/ci/github-actions.yml) を `.github/workflows/` に置き、`SPEC`、`ADAPTER`、`IMPL` を書き換える。

- 毎回の PR: `trs check` と `trs conform` (サンドボックスと決定性の確認は既定で有効)。アダプタが `trs adapter init` の Python なら、その前に `ty check` (`ADAPTER_SRC`)。不一致があれば、縮めた反例を artifact として保存する。最後に `trs report` を、失敗したときも含めて、実行の Summary に書く。
- 手動実行 (`workflow_dispatch`) のときだけ、universalmutator で実装を変異させ、変異体ごとに `trs conform` を走らせる。変異体が残れば、照合が弱いところがある。universalmutator は trs の flake にある (`nix shell github:LITl-l/trs#universalmutator`)。

## 開発

```sh
nix develop -c pytest -q   # 全テスト (quint が要るものを含む)
HYPOTHESIS_PROFILE=nightly nix develop -c pytest -q tests/test_properties.py   # 性質のテストを、新しい例で多く
nix develop -c ty check    # 型
nix develop -c ruff check  # src/ の注釈: Any と注釈のない引数・戻り値を禁止する
```

Nix のビルドは `-m "not quint"` のテストだけを走らせる。`nix flake check` は、ビルドに加えて ty と ruff も走らせる。

`.github/workflows/ci.yml` は、PR ごとに `nix flake check`、全テスト、サンドボックス下の `conform`、`selftest/` の検査と自己照合を走らせる。`properties.yml` は、性質のテストを毎晩、新しい例で走らせる。`mutation.yml` は週 1 回、参照実装の変異と、trs 自身 (`protocol.py`、`quint/values.py`、`conform.py` の `shrink`) の変異を走らせる。trs 自身の変異体ごとに quint を使わないテストを走らせ、生き残った変異体の差分を artifact に残す。生き残りはテストの弱いところで、ジョブは落とさない。

性質のテスト (`tests/test_properties.py`、生成器は `tests/strategies.py`) は、Hypothesis で入力を生成して、trs の純粋な部分 (観測の形の検査、並べ替え、JSON Schema、Quint の値、縮小) が満たすべき性質を確かめる ([ADR 0012](docs/adr/0012-testing-trs-itself.md))。既定では毎回同じ例を使う (`derandomize`)。PR の失敗は、その PR の変更による。毎晩の実行で失敗したら、表示される `@reproduce_failure` をテストに付けて手元で再現する。

### 検証用プロジェクト (`validation/`)

会議室の予約サービス (仕様、HTTP サーバーの実装、アダプタ) に trs を利用者と同じ使い方でかけ、埋め込んだ不具合や設計の誤りを見つけるか、実装の変異体を殺せるかを報告にまとめる ([validation/README.md](validation/README.md))。CI にはしない。大きな変更の前後で手で走らせ、`validation/reports/` の報告と比べる。

```sh
nix run ./validation#validate
```

### trs 自身の判断の仕様 (`selftest/`)

`selftest/Conform.qnt` は、アダプタの振る舞い (正しい、形の誤り、未知のタグ、値の違い、答えが変わる、エラー応答、無応答、終了) と、それが起きる場所 (`case` / `step`) ごとに、`trs conform` が報告する終了コードと指摘の種類を決定表にしたものである ([ADR 0012](docs/adr/0012-testing-trs-itself.md))。trs 自身で検査し、照合する。

```sh
PYTHONPATH=src nix develop -c python3 -m trs check selftest/Conform.qnt
PYTHONPATH=src nix develop -c python3 -m trs conform selftest/Conform.qnt \
  --adapter "python3 selftest/adapter.py" --adapter-timeout 300   # 約 3 分
```

- `selftest/adapter.py` は、入力ごとに `trs conform tests/fixtures/Settings.qnt` を、その振る舞いをする偽のアダプタ (`selftest/fake.py`、参照アダプタを中継して誤らせる) で走らせ、終了コードと指摘の種類を返す。
- **trs の判断を変えるときは、先にこの仕様を直す。** 仕様を直さずに振る舞いを変えると、CI の自己照合が `mismatch` を報告する。

## ライセンス

MIT。[LICENSE](LICENSE) を参照。
