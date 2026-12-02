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
