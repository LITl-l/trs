/// VAL-1 会議室の予約 (trs の検証用プロジェクト、ADR 0012 の 7、第 1 段階)
///
/// @source SRC-1 予約の規則 (この検証用に定めたもの。validation/README.md)
/// @story US-01 メンバーとして、空いている会議室の枠を予約し、自分の予約を取り消したい。予定を確保できるように。
/// @story US-02 管理者として、他人の予約も取り消したい。会議室の利用を調整できるように。
///
/// 人が所有する: 型 / AC の pre・post / Inv_* / Witness_*。AI が書いてよいのは action 本体のみ。
module Booking {

  // ---------- 因子 ----------

  /// @factor 権限 @status fixed @basis SRC-1 §1
  type Role = Admin | Member | Viewer
  /// @factor 操作 @status fixed @basis SRC-1 §2
  type Op = Reserve | Cancel
  /// @factor 枠の状態 (操作する人から見て) @status fixed @basis SRC-1 §2
  type Slot = Free | MineTaken | OthersTaken

  /// @outcome 操作の結果
  type Result = Booked | Cancelled | Conflict | NotFound | Forbidden

  pure val ROLES = Set(Admin, Member, Viewer)
  pure val OPS = Set(Reserve, Cancel)
  pure val SLOTS = Set(Free, MineTaken, OthersTaken)

  type Input = { role: Role, op: Op, slot: Slot }

  /// 閲覧者は予約できないので、閲覧者自身の予約がある枠 (Viewer, MineTaken) は起こりえない。
  pure val ALL_INPUTS: Set[Input] =
    tuples(ROLES, OPS, SLOTS)
      .map(t => { role: t._1, op: t._2, slot: t._3 })
      .filter(i => not(i.role == Viewer and i.slot == MineTaken))

  // ---------- AC ----------

  type AC = ViewerDenied | ReserveFree | ReserveTaken | CancelOwn | CancelOthersAsAdmin | CancelOthersDenied | CancelFree
  pure val ACS = Set(ViewerDenied, ReserveFree, ReserveTaken, CancelOwn, CancelOthersAsAdmin, CancelOthersDenied,
                     CancelFree)

  /// ViewerDenied        = UC-01/AC-例外-001 閲覧者は予約も取り消しもできない
  ///   @basis SRC-1 §1
  /// ReserveFree         = UC-01/AC-正常-001 空いている枠は予約できる
  ///   @witness Witness_SomeBooking @basis SRC-1 §2.1
  /// ReserveTaken        = UC-01/AC-例外-002 埋まっている枠は、誰の予約でも予約できない (二重予約の防止)
  ///   @witness Witness_Conflict @basis SRC-1 §2.1
  /// CancelOwn           = UC-02/AC-正常-001 自分の予約は取り消せる
  ///   @basis SRC-1 §2.2
  /// CancelOthersAsAdmin = UC-02/AC-正常-002 管理者は他人の予約を取り消せる
  ///   @witness Witness_AdminOverride @basis SRC-1 §2.2
  /// CancelOthersDenied  = UC-02/AC-例外-001 メンバーは他人の予約を取り消せない
  ///   @basis SRC-1 §2.2
  /// CancelFree          = UC-02/AC-例外-002 予約のない枠は取り消せない
  ///   @basis SRC-1 §2.2
  pure def acId(ac: AC): str = match ac {
    | ViewerDenied        => "UC-01/AC-例外-001"
    | ReserveFree         => "UC-01/AC-正常-001"
    | ReserveTaken        => "UC-01/AC-例外-002"
    | CancelOwn           => "UC-02/AC-正常-001"
    | CancelOthersAsAdmin => "UC-02/AC-正常-002"
    | CancelOthersDenied  => "UC-02/AC-例外-001"
    | CancelFree          => "UC-02/AC-例外-002"
  }

  pure def pre(ac: AC, i: Input): bool = match ac {
    | ViewerDenied        => i.role == Viewer
    | ReserveFree         => i.role != Viewer and i.op == Reserve and i.slot == Free
    | ReserveTaken        => i.role != Viewer and i.op == Reserve and i.slot != Free
    | CancelOwn           => i.role != Viewer and i.op == Cancel and i.slot == MineTaken
    | CancelOthersAsAdmin => i.role == Admin and i.op == Cancel and i.slot == OthersTaken
    | CancelOthersDenied  => i.role == Member and i.op == Cancel and i.slot == OthersTaken
    | CancelFree          => i.role != Viewer and i.op == Cancel and i.slot == Free
  }

  pure def post(ac: AC, i: Input): Result = match ac {
    | ViewerDenied        => Forbidden
    | ReserveFree         => Booked
    | ReserveTaken        => Conflict
    | CancelOwn           => Cancelled
    | CancelOthersAsAdmin => Cancelled
    | CancelOthersDenied  => Forbidden
    | CancelFree          => NotFound
  }

  pure def decide(i: Input): Result =
    ACS.fold(Forbidden, (acc, ac) => if (pre(ac, i)) post(ac, i) else acc)

  /// @rule R-01 @ears ubiquitous @basis SRC-1 §1
  /// システムは、閲覧者の操作で予約表を変えてはならない
  pure val R01: bool = ALL_INPUTS.forall(i => i.role == Viewer implies decide(i) == Forbidden)

  /// @rule R-02 @ears ubiquitous @basis SRC-1 §2.1
  /// システムは、埋まっている枠への予約を受け付けてはならない
  pure val R02: bool = ALL_INPUTS.forall(i => (i.op == Reserve and i.slot != Free) implies decide(i) != Booked)

  // ---------- 予約表 (状態あり): 決定表 decide をそのまま遷移に使う ----------

  type User = Alice | Bob | Carol | Dave
  type Room = R1 | R2
  type Time = Morning | Afternoon
  /// 枠を持つ人。Nobody は空き
  type Holder = Nobody | By(User)
  /// 最後の操作の結果。NoRequest は、まだ何もしていないこと
  type Last = NoRequest | Did(Result)

  pure val USERS = Set(Alice, Bob, Carol, Dave)
  pure val ROOMS = Set(R1, R2)
  pure val TIMES = Set(Morning, Afternoon)

  pure def roleOf(u: User): Role = match u {
    | Alice => Member
    | Bob   => Member
    | Carol => Admin
    | Dave  => Viewer
  }

  /// @observe
  var table: (Room, Time) -> Holder
  /// @observe
  var last: Last
  var overridden: bool

  pure def slotFor(u: User, h: Holder): Slot = match h {
    | Nobody => Free
    | By(owner) => if (owner == u) MineTaken else OthersTaken
  }

  action apply(u: User, op: Op, r: Room, t: Time): bool = {
    val h = table.get((r, t))
    val i = { role: roleOf(u), op: op, slot: slotFor(u, h) }
    val res = decide(i)
    all {
      table' = match res {
        | Booked    => table.set((r, t), By(u))
        | Cancelled => table.set((r, t), Nobody)
        | _         => table
      },
      last' = Did(res),
      overridden' = (overridden or (res == Cancelled and i.slot == OthersTaken)),
    }
  }

  action reserve(u: User, r: Room, t: Time): bool = apply(u, Reserve, r, t)
  action cancel(u: User, r: Room, t: Time): bool = apply(u, Cancel, r, t)

  action init = all {
    table' = tuples(ROOMS, TIMES).mapBy(_ => Nobody),
    last' = NoRequest,
    overridden' = false,
  }

  action step = {
    nondet u = USERS.oneOf()
    nondet r = ROOMS.oneOf()
    nondet t = TIMES.oneOf()
    any { reserve(u, r, t), cancel(u, r, t) }
  }

  // ---------- 不変条件 (人が所有) ----------
  /// @rule R-01 (状態側) 閲覧者は枠を持たない
  val Inv_ViewerHoldsNothing: bool = tuples(ROOMS, TIMES).forall(k => table.get(k) != By(Dave))

  // ---------- witness ----------
  /// @ac UC-01/AC-正常-001 どこかの枠が予約されている
  val Witness_SomeBooking: bool = tuples(ROOMS, TIMES).exists(k => table.get(k) != Nobody)
  /// @ac UC-01/AC-例外-002 二重予約が拒まれた
  val Witness_Conflict: bool = last == Did(Conflict)
  /// @ac UC-02/AC-正常-002 管理者が他人の予約を取り消した
  val Witness_AdminOverride: bool = overridden

  // ---------- 具体例: 人が書く手順と、その答え (ADR 0014) ----------
  /// UC-01/AC-正常-001 取り消した枠は、ほかの人が予約できる
  ///   @basis SRC-1 §2.1, §2.2
  run Example_ReuseAfterCancel =
    init.then(reserve(Alice, R1, Morning)).then(cancel(Alice, R1, Morning)).then(reserve(Bob, R1, Morning))
      .expect(table.get((R1, Morning)) == By(Bob))
  /// 誤答: 取り消したあとも、枠は元の人のもの
  run Twin_CancelKeepsOwner =
    init.then(reserve(Alice, R1, Morning)).then(cancel(Alice, R1, Morning))
      .expect(table.get((R1, Morning)) == By(Alice))
}
