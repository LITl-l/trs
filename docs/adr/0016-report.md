# 0016. 結果を 4 つに分けて報告する (`trs report`)

- 状態: 採用
- 日付: 2026-12-20

## 背景

`trs check` と `trs conform` は、指摘がなければ `0 finding(s)` とだけ出す。何を調べて 0 件だったのかは、出力から分からない。たとえば次のことは、0 件のときに見えない。

- `Inv_*` は `--max-steps` のステップ数までしか調べていない。
- `@observe` のない状態変数は、実装と比べていない。
- `conform` の流れは乱択のトレースで、すべての経路ではない。
- `--no-verify` なら、`Inv_*` と `Witness_*` を調べていない。

材料の一部は、すでに出力にある (`coverage:`、`unexercised` の指摘など)。ただし、`check` と `conform` に分かれていて、「何を確かめ、何を前提にしたか」を 1 か所では示していない。

PDD Kit (githubnext/pdd-kit) との比較で、結果を 4 つ (確認済み / 照合済み / 前提 / 対象外) に分けて報告する考え方を、取り入れる候補にした。優先順位は 4 番目で、canary (0013)、具体例 (0014)、仕様のミューテーション (0015) のあとにした。それらの結果を並べ直すことが、中身の大半だからである。

## 決定

### 1. `check --json FILE` / `conform --json FILE`: 調べたことを記録する

- ふだんの出力と終了コードは変えない。指摘があっても記録を書く (道具のエラーで終わったときは書かない)。
- 記録には、仕様のファイル名、モジュール名、仕様の SHA-256、オプション、指摘を入れる。加えて、実行してはじめて分かることを入れる。
  - `check`: `ALL_INPUTS` の数、AC の ID、規則の ID、`Inv_*` と `Witness_*` を実際に調べた深さ (すべての経路が途中で止まれば、その深さ。0013)
  - `conform`: 比べた入力の数、比べた実行の数、`Witness_*` ごとの成り立った実行の数、比べた具体例、送ったステップの数 (Quint が記録した action の名前ごと)、それを再生したモデルの action
- 仕様から読めること (`Inv_*` の名前、`@observe` の有無、action の引数など) は、記録に入れない。`report` が仕様から読む。

### 2. `trs report SPEC [--check FILE] [--conform FILE]`: 4 つに分けて示す

Markdown を標準出力に書く。CI では `$GITHUB_STEP_SUMMARY` に書く。

| 区分 | 載せるもの |
|---|---|
| Findings | 両方の記録の指摘 |
| Checked on the spec (`trs check`) | 決定表に漏れ・重なり・空虚な AC がないこと (`ALL_INPUTS` の数と AC の数)、成り立つ規則、N ステップ以内で成り立つ `Inv_*`、届く `Witness_*`、成り立つ具体例、拒否される誤答、`conform` が生成したトレースを再生できること |
| Compared with the implementation (`trs conform`) | 実装が全入力で `decide` と同じ答えを返すこと、比べた実行の数と観測した変数、送ったステップの数、実装で成り立った `Witness_*`、比べた具体例 |
| Assumed (nothing above checks these) | 入力は `ALL_INPUTS` のもの (その docstring を添える)、`Inv_*` と `Witness_*` は N ステップまで、流れは乱択のトレースと具体例だけ、アダプタの写像は正しい、サンドボックスを外したこと |
| Not covered | `@observe` のない状態変数、どの比べたステップも (直接にも、ほかの action を通しても) 通らなかった引数つきの action、`--no-verify` で飛ばした `Inv_*` / `Witness_*`、記録のない側 (仕様か実装) |

- 指摘のある項目は Findings にだけ載せ、Checked と Compared には載せない。同じ項目を「確かめた」と「指摘がある」の両方に載せないためである。
- `ALL_INPUTS` の docstring は、仕様の所有者が書いた前提として、そのまま載せる (Booking では「閲覧者自身の予約がある枠は起こりえない」)。
- ほかの action から呼ばれるだけの action (Booking の `apply`) は、呼ぶ側の action が通れば、通ったものとする。トレースに自分の名前で現れないからである。

### 3. 古い記録は読まない

- 記録の SHA-256 が仕様と違えば、終了コード 2 で止める (`made from another version of Settings.qnt: run trs check again`)。古い結果を、今の仕様の保証として示さないためである。
- 種類 (`check` / `conform`) やモジュールが違う記録も、同じく止める。
- `report` 自体は報告なので、指摘があっても終了コード 0。

## 結果

- `tests/fixtures/Settings.qnt` (`check` と `conform --seed 1`): Checked に 7 項目、Compared に 5 項目が出る。Not covered は、`@observe` のない `hadError`、`op`、`role` である。
- 検証用プロジェクトの `Booking.qnt`: Assumed に `ALL_INPUTS` の docstring が出る。Not covered に `overridden` (`@observe` なし) が出る。`apply` は Not covered に出ない。
- CI の例 (`examples/ci/github-actions.yml`) は、`check` と `conform` に `--json` を付け、最後に `report` を Summary に書く (失敗したときも)。
- `check` が REPL で評価する式が 1 つ増える (AC の ID の一覧)。

### 今後の候補

- `trs mutate --json` の survivor を、Not covered に載せる。
- `Witness_*` を持たない AC (状態を持つ流れで、どの実行も通ったか分からない AC) を、Not covered に載せる。今は AC と `Witness_*` の対応が docstring の `@witness` にしかなく、規約になっていない。

## 却下した案

- **`check` と `conform` の出力の最後に、それぞれ 4 区分を出す**: 2 つの出力に分かれたままで、両方を合わせた範囲が見えない。ふだんの出力も長くなる。
- **`report` が `check` と `conform` を実行する**: `conform` のオプション (アダプタ、サンドボックス、seed、トレースの数) をすべて持つことになる。CI では `check` と `conform` がすでに走るので、二度走らせることにもなる。
- **前提を仕様に書く規約 (`@assume` など) を設ける**: 今ある docstring (`ALL_INPUTS`) で足りるかを、まず使って確かめる。
- **古い記録も警告を出して読む**: 警告は読み飛ばされやすい。仕様を変えたら検査をやり直すべきなので、止める。
