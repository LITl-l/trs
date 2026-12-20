# trs の検証用プロジェクト: 会議室の予約

trs を利用者と同じ使い方で回し、trs の狙い (仕様と実装の食い違いを見つけること) にどれだけ届いているかを報告にまとめる ([ADR 0012](../docs/adr/0012-testing-trs-itself.md) の 7)。**CI にはしない。** 合否は決めず、trs の版ごとに報告を比べて人が判断する。

```sh
nix run ./validation#validate                      # 報告を validation-report.md に書く (40〜60 分)
nix run ./validation#validate -- --mutants all     # 実装の変異体をすべて照合する (数時間)
nix run ./validation#validate -- --out validation/reports/$(date +%F).md
```

trs は flake input (`path:..`) として参照する。作業ツリーの trs がそのまま使われる。

## 中身

| ファイル | 役割 |
|---|---|
| `spec/Booking.qnt` | 仕様。決定表 (権限 × 操作 × 枠の状態 → 結果) と、それを遷移に使う予約表の流れ。取り消した枠の再予約を具体例 (`Example_ReuseAfterCancel`) と誤答 (`Twin_CancelKeepsOwner`) で固定している (ADR 0014) |
| `app/server.py` | 実装。標準ライブラリの HTTP サーバー。リクエストを 1 つずつ処理する |
| `adapter.py` | アダプタ。`trs adapter describe` の出力から書いた。抽象的な値と HTTP の対応をファイルの先頭にまとめ、`ty check` で検査できる型を付けている |
| `validate.py` | 下の手順を順に行い、報告を書く |
| `reports/` | 取った報告。比べる基準にする |

## 報告の中身

1. `trs check` / `trs matrix`: 仕様の設計の検査
2. `trs adapter describe`: アダプタが受け取るメッセージ
3. `trs conform`: 正しい実装と一致するか
4. 実装に埋め込んだ不具合 (`BOOKING_BUGS`、`app/server.py` の先頭に一覧) を、`conform` が `mismatch` として見つけるか。決定表 (`case`) と流れ (`step`) のどちらで見つけたか
5. 仕様に埋め込んだ設計の誤り (抜け、重なり、規則の破れ、空虚な AC、届かない witness、不変条件の破れ) を、`trs check` が見つけるか
6. 実装の変異体 (universalmutator) を、`conform` が殺せた割合。不一致で殺したか、エラー (サーバーが起動しない、など) で殺したかを分ける。生き残った変異体の差分を載せる。振る舞いの変わらない変異も混ざるので、人が読んで分ける

## 予約の規則 (SRC-1)

### §1 権限

- 利用者は、管理者 (Admin)、メンバー (Member)、閲覧者 (Viewer) のどれかである。
- 閲覧者は、予約も取り消しもできない (403)。

### §2 予約と取り消し

会議室は 2 つ (room-1, room-2)、枠は午前と午後 (am, pm) の 2 つである。

#### §2.1 予約

- 空いている枠は予約できる (201)。
- 埋まっている枠は、自分の予約でも他人の予約でも予約できない (409)。

#### §2.2 取り消し

- 自分の予約は取り消せる (204)。
- 管理者は他人の予約を取り消せる (204)。メンバーは他人の予約を取り消せない (403)。
- 予約のない枠は取り消せない (404)。

## 段階

ADR 0012 の 7 を参照。今は第 1 段階 (予約・取り消し・一覧、役割と持ち主による認可)。
