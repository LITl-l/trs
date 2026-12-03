# trs

TRS (テスト要求仕様) — 人が所有する振る舞い仕様を検査し、実装がその仕様に沿っているかを確かめるツール。

- **設計の検査** (`trs check`, `trs matrix`): 仕様そのものに未定義・重複・空虚な AC・規則違反・不変条件違反・到達しない witness がないか
- **適合の検査** (予定): 実装が仕様どおりに振る舞うか — 決定事項は [`docs/adr/`](docs/adr/)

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
| docstring `@coverage all` (因子の型) | 網羅のためだけに置く因子。`trs matrix` の警告を止める |

例: [`tests/fixtures/Settings.qnt`](tests/fixtures/Settings.qnt)

どのモジュールにも `init` と `step` が要る (無いと `quint compile` が QNT404 で失敗する)。決定表だけの仕様には、中身のない定義を置く。

```quint
action init = all { x' = 0 }
action step = all { x' = x }
```

`acId` は `str` を返す。`@rule` の docstring は規則 ID から始める (`/// @rule R-01 ...`)。

## オプション

| オプション | 対象 | 意味 |
|---|---|---|
| `--main NAME` | `check` / `matrix` | 読むモジュール。既定はファイル名の stem。仕様内に存在する名前でなければならない (無ければ終了コード 2) |
| `--max-steps N` | `check` | `Inv_*` と `Witness_*` は N ステップまでしか検査しない (既定 10)。それより深い違反や到達は見えない |
| `--no-verify` | `check` | Apalache を使う検査 (`Inv_*` / `Witness_*`) を飛ばす |
| `--max-refs N` | `matrix` | 1 行に出す参照の上限 (既定 4) |

## 開発

```sh
nix develop -c pytest -q   # 全テスト (quint が要るものを含む)
```

Nix のビルドは `-m "not quint"` のテストだけを走らせる。
