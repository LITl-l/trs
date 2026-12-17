/// trs conform が、アダプタの振る舞いをどう報告するか (ADR 0012 の 3)
///
/// @source SRC-1 ADR 0004 trs がテストランナーになる (終了コード、決定性の確認)
/// @source SRC-2 ADR 0011 観測の形を型で検査する (形の誤りは終了コード 2、未知のタグは mismatch)
/// @story US-01 trs の開発者として、変更が trs の判断と食い違っていないかを知りたい。判断を変えるときは、この仕様を先に直す。
///
/// 照合: selftest/adapter.py が、入力の振る舞いをする偽のアダプタ (selftest/fake.py) で
/// `trs conform tests/fixtures/Settings.qnt` を走らせ、終了コードと指摘の種類を返す。
module Conform {

  // ---------- 因子 ----------

  /// @factor アダプタの振る舞い @status fixed @basis SRC-1, SRC-2
  type Behavior =
    | Correct      // 参照アダプタのまま
    | WrongShape   // 観測の JSON の形が仕様の型と違う (bool の代わりの整数など)
    | UnknownTag   // 仕様にないタグを返す (実装がモデルにない状態に入った)
    | WrongValue   // 形は合うが値が違う (実装の不具合)
    | Flaky        // 同じことを 2 回尋ねると答えが変わる
    | ErrorReply   // {"error": ...} を返す
    | Silent       // 答えない
    | Crash        // 途中で終了する
  /// @factor 振る舞いが起きる場所 @status fixed @basis SRC-1, SRC-2
  type Where = InCase | InStep

  type Input = { behavior: Behavior, where: Where }

  pure val BEHAVIORS = Set(Correct, WrongShape, UnknownTag, WrongValue, Flaky, ErrorReply, Silent, Crash)
  pure val WHERES = Set(InCase, InStep)
  pure val ALL_INPUTS: Set[Input] = tuples(BEHAVIORS, WHERES).map(t => { behavior: t._1, where: t._2 })

  // ---------- 結果 ----------

  /// @outcome 終了コード: 0 = Clean、1 = Findings、2 = Failed
  type Exit = Clean | Findings | Failed
  /// @outcome 報告する指摘の種類
  type Kind = Mismatch | Nondeterministic | Unexercised
  type Outcome = { exit: Exit, findings: Set[Kind] }

  // ---------- AC ----------

  type AC = Agrees | ShapeIsTheAdapters | BrokenProtocolIsTheAdapters | DifferenceIsAMismatch | UnstableIsNondeterministic
  pure val ACS = Set(Agrees, ShapeIsTheAdapters, BrokenProtocolIsTheAdapters, DifferenceIsAMismatch,
                     UnstableIsNondeterministic)

  /// Agrees                      = SELF/AC-01 正しいアダプタは、指摘なしで終わる
  ///   @basis SRC-1
  /// ShapeIsTheAdapters          = SELF/AC-02 観測の形の誤りは、アダプタのエラーとして終了コード 2 で止まる
  ///   @basis SRC-2 決定 2
  /// BrokenProtocolIsTheAdapters = SELF/AC-03 エラー応答・無応答・終了は、アダプタのエラーとして終了コード 2 で止まる
  ///   @basis SRC-1、README の終了コード
  /// DifferenceIsAMismatch       = SELF/AC-04 値の違いと、仕様にないタグは、mismatch として終了コード 1
  ///   @basis SRC-2 決定 2 (未知のタグは mismatch)
  /// UnstableIsNondeterministic  = SELF/AC-05 答えが変わるアダプタは、nondeterministic として終了コード 1
  ///   step では、比べられなかったトレースを witness の到達に数えないので、どのトレースも比べられなければ
  ///   Witness_* は unexercised にもなる (偽のアダプタは、どのトレースでも 2 回の再生の答えを変える)
  ///   @basis SRC-1 決定性の確認、witness の到達
  pure def acId(ac: AC): str = match ac {
    | Agrees                      => "SELF/AC-01"
    | ShapeIsTheAdapters          => "SELF/AC-02"
    | BrokenProtocolIsTheAdapters => "SELF/AC-03"
    | DifferenceIsAMismatch       => "SELF/AC-04"
    | UnstableIsNondeterministic  => "SELF/AC-05"
  }

  pure def pre(ac: AC, i: Input): bool = match ac {
    | Agrees                      => i.behavior == Correct
    | ShapeIsTheAdapters          => i.behavior == WrongShape
    | BrokenProtocolIsTheAdapters => Set(ErrorReply, Silent, Crash).contains(i.behavior)
    | DifferenceIsAMismatch       => Set(WrongValue, UnknownTag).contains(i.behavior)
    | UnstableIsNondeterministic  => i.behavior == Flaky
  }

  pure def post(ac: AC, i: Input): Outcome = match ac {
    | Agrees                      => { exit: Clean, findings: Set() }
    | ShapeIsTheAdapters          => { exit: Failed, findings: Set() }
    | BrokenProtocolIsTheAdapters => { exit: Failed, findings: Set() }
    | DifferenceIsAMismatch       => { exit: Findings, findings: Set(Mismatch) }
    | UnstableIsNondeterministic  =>
        if (i.where == InStep) { exit: Findings, findings: Set(Nondeterministic, Unexercised) }
        else { exit: Findings, findings: Set(Nondeterministic) }
  }

  pure def decide(i: Input): Outcome =
    ACS.fold({ exit: Failed, findings: Set() }, (acc, ac) => if (pre(ac, i)) post(ac, i) else acc)

  /// @rule R-01 @ears ubiquitous @basis SRC-1
  /// 終了コード 2 のときは、指摘を報告しない (指摘は、アダプタが最後まで答えたときだけ意味を持つ)
  pure val R01: bool = ALL_INPUTS.forall(i => decide(i).exit == Failed implies decide(i).findings == Set())

  /// @rule R-02 @ears ubiquitous @basis SRC-1
  /// 終了コード 1 は、指摘があるときだけ。終了コード 0 は、指摘がないときだけ
  pure val R02: bool = ALL_INPUTS.forall(i =>
    (decide(i).exit == Findings implies decide(i).findings != Set())
    and (decide(i).exit == Clean implies decide(i).findings == Set()))

  /// @rule R-03 @ears ubiquitous @basis SRC-2
  /// 同じ振る舞いは、case と step のどちらで起きても同じ終了コードになる
  pure val R03: bool = ALL_INPUTS.forall(i => ALL_INPUTS.forall(j =>
    i.behavior == j.behavior implies decide(i).exit == decide(j).exit))

  // 決定表だけの仕様: 状態は持たない
  action init = true
  action step = true
}
