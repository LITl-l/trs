# 0015. 仕様のミューテーション (`trs mutate`)

- 状態: 採用
- 日付: 2026-12-20

## 背景

`trs check` は、仕様にある規則・不変条件・witness・具体例・誤答が成り立つかを確かめる。しかし、それらが仕様のどこを押さえているかは分からない。AC の答えを書き換えても、どの検査も気づかないなら、その答えは仕様に書いてあるだけで、どの検査にも支えられていない。実装のミューテーションテスト (0012 の 3) が「テストが実装のどこを押さえているか」を測るのと同じことを、仕様と、仕様の検査について行う。

PDD Kit (githubnext/pdd-kit) との比較で、仕様のミューテーションを取り入れる候補の 2 番目にした (優先順位は、canary (0013)、具体例 (0014) のあと)。

### 試作で確認したこと (Quint 0.33.1)

- `quint parse` / `quint compile` の IR には、ソースの位置 (source map) が出ない。IR を書き換えて Quint の文字列に戻す手段もない。ミュータントはソースの文字列から作り、`quint compile` が通るものだけを使う。
- 静的な検査と具体例の検査 (`static_findings` と `example_findings`) は、1 つのミュータントに数秒かかる。複数のミュータントを同時に調べられる。
- Apalache の検査 (`Inv_*` / `Witness_*`) は、1 つのミュータントに 1 分ほどかかる。Apalache のサーバーは決まったポートを使うので、同時には走らせられない。

## 決定

### 1. ミュータント: 人が所有する部分を 1 か所だけ変える

| 演算 | 対象 | 例 |
|---|---|---|
| 答えの差し替え | `post` の各腕のうち、右辺が引数のない構成子のもの。結果の sum type のほかの構成子に変える | `post ViewerDenied: Rejected -> KeptWithError` |
| 条件の削除 | `pre` の各腕を、最上位の `and` で分けた条件から 1 つ除く (条件が 1 つの腕は変えない) | `pre BasicSaved: without \`i.net == NetOk\`` |
| 更新の削除 | `action` の中の `x' = 式` を `x' = x` にする (`@observe` に限らず、状態変数すべて) | `respond: hadError' = hadError instead of \`true\`` |

- 更新の削除は、`init` と、`init` が呼ぶ action (`initWith` など) では行わない。変数に値がなくなるだけで、仕様の答えは変わらない。
- 文字列とコメントの中は変えない。
- 対象は trs の名前の規約 (`pre` / `post` / `action`) で探す。ほかの部分 (`decide`、規則、`Inv_*` など) は変えない。検査そのものを変えると、何を測っているかが分からなくなるからである。

### 2. 殺した (killed) と生き残った (survivor)

- 元の仕様の指摘を基準にする。ミュータントで基準にない指摘が出れば killed、出なければ survivor とする。元の仕様に指摘があっても使える。
- 既定では、静的な検査と具体例の検査 (Apalache を使わない。`check --no-verify` と同じ) で調べる。`--jobs N` (既定 4) 個を同時に調べる。
- `--verify` を付けると、survivor だけを `Inv_*` と `Witness_*` でも調べる (1 つずつ。`--max-steps` は `check` と同じ)。
- `quint compile` が通らないミュータントは数えるが、調べない (`mutants: 18 (2 not valid Quint, skipped)`)。
- 検査が失敗したミュータント (canary が成り立つなど) は `[stopped]` と表示する。検査が変化に気づいたので、survivor には含めない。

### 3. 報告であって、判定ではない

```
mutants: 18
killed: 15 (by example 11, overlap 4, rule 1, twin 4)
survived: 3 (no static checks and examples noticed)
  [survivor] line 74 post ViewerDenied: Rejected -> KeptWithError
  [survivor] line 146 respond: hadError' = hadError instead of `true`
  [survivor] line 147 respond: ui' = ui instead of `Denied`
```

- 終了コードは、survivor があっても 0 にする (仕様か道具のエラーだけが 2)。survivor は、検査を書き足す場所の候補である。わざと決めていない部分 (どちらの答えでもよい) もあり、それを決めるのは仕様の所有者である。
- `killed` の内訳は、新しい指摘の種類ごとの数である。1 つのミュータントが複数の種類で殺されることがある。

## 結果

- `tests/fixtures/Settings.qnt`: ミュータント 18、既定で survivor 3 (53 秒)、`--verify` で survivor 2 (4 分 43 秒)。
  - `post ViewerDenied: Rejected -> KeptWithError`: 閲覧者の答えを押さえるのは `Twin_ViewerSaves` (誤答: `saved`) だけで、`KeptWithError` でも `saved` は偽のままなので、誤答は拒否されたままである。閲覧者の答えを決める具体例がない。
  - `respond: hadError' = hadError instead of \`true\``: 静的な検査と具体例では気づかず、`Witness_RetrySaved` (`--verify`) が気づく。
  - `respond: ui' = ui instead of \`Denied\``: 拒否されたあとの画面を押さえる検査がない。
- 検証用プロジェクトの `Booking.qnt`: ミュータント 49、既定で survivor 18 (2 分 23 秒)、`--verify` で survivor 9 (44 分 35 秒)。
  - `--verify` で殺されたのは、`Witness_Conflict` (`ReserveTaken` の答え)、`Witness_AdminOverride` (`CancelOthersAsAdmin` の答えと `overridden` の更新)、`last` の更新である。witness は、AC の答えを押さえる検査としても働く。
  - `post CancelOthersDenied: Forbidden -> Cancelled` などが残る。「メンバーは他人の予約を取り消せない」を押さえる規則・不変条件・具体例がない。メンバーが他人の予約を取り消せる仕様に変わっても、どの検査も気づかない。
  - `post CancelFree: NotFound -> ...` も残る。予約のない枠を取り消したときの答えを押さえる検査がない。
  - `pre CancelOwn: without \`i.role != Viewer\``: `ALL_INPUTS` が (閲覧者, 自分の予約) を除くので、この条件は答えを変えない (等価なミュータント)。survivor でも、検査を足す必要はない。
- `--verify` は遅い。survivor 1 つに、`check` の Apalache の部分 1 回分 (Booking では 2 分半ほど) かかる。
- ミュータントが文字列で作られるので、規約から外れた書き方 (`post` を `match` で書かないなど) では、そこのミュータントが作られない。作られた数が少なければ、`mutants:` の数で分かる。

### 今後の演算の候補

- action の条件 (`all { ui == Editing, ... }` のガード) を 1 つ除く。実行できる手順が増えるので、`check` の再生 (0010) と `Inv_*` が意味を持つ。
- `pre` の比較演算子や集合の要素を変える。

## 却下した案

- **IR を書き換える**: IR から Quint の文字列に戻す手段がなく、行の位置も出ない。利用者に見せる「どこを変えたか」が作れない。
- **survivor があれば終了コード 1 にする**: わざと決めていない部分もあるので、survivor が 0 であることは目標ではない。CI で止めると、検査を足すより、仕様を規約から外す方に向かう。
- **既定で Apalache も使う**: 1 つのミュータントに 1 分ほどかかり、同時に走らせられない。静的な検査と具体例で殺せるものを先に除き、残りだけを `--verify` で調べる。
- **`decide`、規則、`Inv_*` も変える**: 検査の側を変えると、仕様の何が押さえられていないかではなく、検査が何に依存するかを測ることになる。
