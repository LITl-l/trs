# 0009. Quint の `invariant` / `observation` 修飾子への移行は、nixpkgs の更新を待って決める

- 状態: 見送り (条件付き)
- 日付: 2026-12-04

## 背景

Quint 0.34 (2026-11-22) は、trs が名前の規約で表していたものを言語に入れた。

| Quint 0.34 | trs の今 |
|---|---|
| `invariant` 修飾子の `val`。`quint run` と `quint verify` が名前で集めて検査する | `Inv_*` という名前の規約。`check` が不変条件ごとに `quint verify --invariant` を 1 回ずつ起動する |
| `observation` 修飾子の `val`。`quint run` は到達したトレースの数を表示する (verbosity 2 以上)。`--observation O` は、O に至るトレースがなければ終了コード 1 になる | `Witness_*` という名前の規約。`check` は `not(Witness_*)` を不変条件として反例を探す。`conform` は、比較したトレースのうち witness を通った数を数える (0004 の改訂) |
| `quint verify --search-observations`。不変条件が成り立った後、observation ごとに最大 1 回、モデル検査を走らせる | `check` が witness ごとに Apalache を 1 回起動する |
| `quint run --witnesses` は非推奨 | 使っていない |

trs が使う Quint は nixpkgs のもので、0.33.1 である。0.33.1 は修飾子を解釈できない。nixpkgs の 0.35.0 への更新 (NixOS/nixpkgs#592314) は、まだ開いている。

## 決定

当面は `Inv_*` / `Witness_*` の名前の規約を続ける。nixpkgs の Quint が 0.34 以上になったら、次の 3 点を別の ADR で決める。

1. **規約を修飾子に移すか。** 移すと既存の仕様が壊れる。移行の間は両方を読むか、一度に切り替えるかも決める。
2. **`check` の検査を Quint に任せるか。** 不変条件は 1 回の `quint verify` でまとめて検査できる。ただし最初の違反で止まるので、違反した不変条件を全部挙げる今の報告は失われる。witness は `--search-observations` に置き換えても、Apalache の起動回数は変わらない。
3. **`conform` の数え方。** Quint の数には、`nondeterministic` として比較から外したトレースも入る。比較したトレースだけを数える今の方法を変える理由は、修飾子に移ること自体からは生まれない。

## 再検討する条件

- nixpkgs-unstable の `quint` が 0.34 以上になり、trs の `flake.lock` がそれを指す。

## 用語の衝突

アダプタのプロトコルの `observation` (アダプタが返す観測値。0004) と、Quint の `observation` 修飾子 (到達を確かめる述語) は別物である。修飾子に移るときは、文書で両者を区別する。プロトコルの鍵の名前は変えない。変えると既存のアダプタが壊れる。

## 却下した案

- **trs の flake で Quint 0.35 を自前でパッケージする**: Quint の npm の依存、Apalache、Rust の評価器の 3 つの版を、trs が追うことになる。配布を Nix に寄せた (0001) 以上、nixpkgs の更新を待つ方が安い。
