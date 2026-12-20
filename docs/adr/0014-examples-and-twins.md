# 0014. 具体例 (`run Example_*`) と誤答 (`run Twin_*`) を仕様に置く

- 状態: 採用
- 日付: 2026-12-20

## 背景

`conform` が状態を持つ流れで比べるのは、`quint run --mbt` が乱択で生成したトレースである。検証用プロジェクト (0012 の 7) で、手順の順序に依存するバグに弱いことが分かった。「取り消した枠を、ほかの人が予約できない」(reuse-after-cancel) は、20 本のトレースのうち 1 本でしか見つからなかった。seed によっては見逃す。

`Witness_*` は、ある状態に到達できることを仕様の上で示すが、実装に流す手順を固定しない。到達するトレースの探索 (`--search-samples`) も乱択である。人が「この手順でこうなる」と決めた具体例を、毎回確実に実装に流す手段がない。

PDD Kit (githubnext/pdd-kit) との比較で、具体例と、わざと間違えた答え (誤答 twin) を仕様に置き、仕様が誤答を拒否するかを確かめる考え方 (SPOT) を、取り入れる候補の 1 番目にした。

- 決定表 (`decide`) には取り入れない。`decide` は入力ごとに答えが 1 つに決まる関数なので、具体例が通れば誤答は自動的に拒否される。全入力を `trs check` と `conform` が調べてもいる。
- 状態を持つ流れには取り入れる。手順と答えの組は、人が仕様で決めたいことそのものである。

### 試作で確認したこと (Quint 0.33.1)

- Quint の `run` 宣言は、`then` でつないだ action の呼び出しと、最後の `expect(条件)` で書ける。IR では `qualifier: "run"` の定義で、本体は `then` / `expect` / `fail` と action の適用の入れ子として読める。
- `quint test --match '^(...)$' --out FILE` は、`passed` と `failed` の名前の一覧を JSON で書く。失敗の理由 (条件が成り立たない、途中の action が実行できない) は JSON になく、文字列の出力にだけある。
- 引数の定数 (`Alice`、`Rect({ w: 1, h: 2 })` など) は、IR から `Rec("w", 1, "h", 2)` のような標準形の式に戻せば、REPL で評価できる。
- 状態のトレース (`--out-itf`) は得られるが、action の名前と引数は入っていない。

## 決定

### 1. 仕様の書き方

```quint
/// UC-01/AC-代替準正常-001 通信の失敗のあと再保存すると、保存される
run Example_RetrySaves =
  initWith(Editor, Change).then(edit).then(save).then(respond(NetFail)).then(retry).then(respond(NetOk))
    .expect(saved and ui == Done)
/// 誤答: 閲覧者でも保存される (R-01)
run Twin_ViewerSaves = initWith(Viewer, Change).then(edit).then(save).then(respond(NetOk)).expect(saved)
```

- `Example_*` も `Twin_*` も、`run` で宣言する。中身は、モジュールの action の呼び出しを `then` でつないだ、決まった手順にする。引数は定数 (値の名前、リテラル、レコード、タプル、集合など) に限る。
- `expect(条件)` は途中にも最後にも置ける。`Example_*` は、最後の呼び出しを `.fail()` で包んでよい (その action は実行できない、という例)。
- 自分で値を選ぶ action (`nondet` を含む action。`init` や `step` など) は呼べない。値を引数で受け取る action (`initWith(r, o)`) を呼ぶ。乱択の手順は、具体例ではないからである。
- `Twin_*` は、最後を `expect(誤った答え)` にする。`fail` は使わない。
- 書き方に合わないものは、`[example]` / `[twin]` の指摘として報告する。

### 2. `trs check`: 仕様で確かめる (Apalache を使わない。`--no-verify` でも行う)

| 種類 | 成り立つべきこと | 指摘 |
|---|---|---|
| `Example_*` | どの呼び出しも実行でき (`.fail()` の呼び出しだけは実行できず)、`expect` が成り立つ | `step 2 save is not enabled` / `its expect does not hold after 6 steps` / `step 2 edit is enabled, but the example says it is not (fail)` |
| `Twin_*` | どの呼び出しも実行でき、最後の `expect` が成り立たない | `the spec accepts this wrong answer` / `step 2 save is not enabled: the twin stops before its expect, ...` |

- どの呼び出しが実行できないかは、trs が REPL で手順をモデルに再生して見る (`conform` と同じ再生)。`expect` が成り立つかは `quint test` の結果 (JSON の `passed`) で見る。失敗の理由の文字列は読まない。
- 誤答が、`expect` の前のステップで実行できずに止まっても、誤答を拒否したことにはしない。それでは、仕様がその答えを決めているかが分からない。

### 3. `trs conform`: 実装に毎回流す

- `Example_*` の手順 (`.fail()` の最後の呼び出しは除く) を、生成したトレースのあとに、トレースと同じく比べる。決定性の確認、縮小、`--record` も同じである。`Twin_*` は流さない (誤りを含むのは `expect` だけで、手順は `Example_*` と変わらない)。
- アダプタに送る action の名前は、生成したトレースで Quint が記録した名前にする。`initWith(r, o)` で再生するステップが `init` として記録されていれば、`initWith(Editor, Change)` は `init` として送る。アダプタは記録された名前しか知らない (0010、0011)。
- 開始時に `examples: Example_RetrySaves (compared after the generated traces)` と表示する。到達の確認 (`coverage:`) の数には、具体例も入る。

## 結果

- 検証用プロジェクトの `Booking.qnt` に `Example_ReuseAfterCancel` を置くと、トレース 3 本でも reuse-after-cancel を毎回見つける (以前は 20 本のうち 1 本)。
- `tests/fixtures/Settings.qnt` に `Example_RetrySaves` と `Twin_ViewerSaves` を足した。`decide` の `ViewerDenied` を `Saved` に変える誤りは、`R01` と `Inv_ViewerNeverSaves` に加えて、`Twin_ViewerSaves` でも報告される。
- `check` が `quint test` と REPL を 1 回ずつ多く呼ぶ (具体例があるときだけ)。
- 手順の順序に依存する経路は、`Witness_*` より強い形で、人が固定できる。README の「順序に依存する経路には witness を書く」という勧めは、具体例を書く勧めになる。

## 却下した案

- **trs 独自の書き方 (docstring の `@example` など) にする**: Quint の `run` は、利用者が `quint test` でそのまま実行でき、型検査も受ける。独自の書き方は trs でしか確かめられない。
- **決定表にも誤答を置く**: 背景のとおり、`decide` では誤答は自動的に拒否される。
- **失敗の理由を `quint test` の文字列から読む**: 書式は版で変わる。実行できない呼び出しは、trs が自分で再生して見る。
- **`Twin_*` の手順も `conform` で流す**: 手順は `Example_*` と同じ形で、誤りは `expect` にしかない。実装に流したい手順は `Example_*` に書く。
- **`expect` の条件を、ステップごとの観測の比較と別に実装で確かめる**: `conform` は全ステップで `@observe` の状態変数を比べるので、`expect` の条件が観測で決まるなら、比較に含まれる。観測できない条件は、実装で確かめる手段がない。
