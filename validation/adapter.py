"""trs adapter for spec/Booking.qnt: drives app/server.py over HTTP.

Written from `trs adapter describe spec/Booking.qnt`. The mapping between the spec's values and the service's is
in one place, at the top: that is the part a person reviews.
"""

import json
import os
import socket
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Literal, NotRequired, TypedDict, assert_never

# ---------- the spec's values (trs adapter describe) ----------

Role = Literal["Admin", "Member", "Viewer"]
Op = Literal["Reserve", "Cancel"]
Slot = Literal["Free", "MineTaken", "OthersTaken"]
Result = Literal["Booked", "Cancelled", "Conflict", "NotFound", "Forbidden"]
User = Literal["Alice", "Bob", "Carol", "Dave"]
Room = Literal["R1", "R2"]
Time = Literal["Morning", "Afternoon"]


class Holder(TypedDict):
    tag: Literal["By"]
    value: "User | Unmapped"


class Did(TypedDict):
    tag: Literal["Did"]
    value: "Result | Unmapped"


class Unmapped(str):
    """A state of the service the spec has no value for. Sent as is: trs reports it as a mismatch."""


# ---------- abstract <-> concrete: review this part ----------

def user_name(u: User) -> str:
    match u:
        case "Alice":
            return "alice"
        case "Bob":
            return "bob"
        case "Carol":
            return "carol"
        case "Dave":
            return "dave"
        case _:
            assert_never(u)


def user_of(name: str) -> "User | Unmapped":
    match name:
        case "alice":
            return "Alice"
        case "bob":
            return "Bob"
        case "carol":
            return "Carol"
        case "dave":
            return "Dave"
        case _:
            return Unmapped(name)


def room_id(r: Room) -> str:
    match r:
        case "R1":
            return "room-1"
        case "R2":
            return "room-2"
        case _:
            assert_never(r)


def slot_id(t: Time) -> str:
    match t:
        case "Morning":
            return "am"
        case "Afternoon":
            return "pm"
        case _:
            assert_never(t)


def result_of(status: int) -> "Result | Unmapped":
    match status:
        case 201:
            return "Booked"
        case 204:
            return "Cancelled"
        case 409:
            return "Conflict"
        case 404:
            return "NotFound"
        case 403:
            return "Forbidden"
        case _:
            return Unmapped(f"HTTP {status}")


def parse_user(s: str) -> User:
    match s:
        case "Alice" | "Bob" | "Carol" | "Dave":
            return s
        case _:
            raise ValueError(f"not a User: {s!r}")


def parse_room(s: str) -> Room:
    match s:
        case "R1" | "R2":
            return s
        case _:
            raise ValueError(f"not a Room: {s!r}")


def parse_time(s: str) -> Time:
    match s:
        case "Morning" | "Afternoon":
            return s
        case _:
            raise ValueError(f"not a Time: {s!r}")


def acting_user(role: Role) -> User:
    """Who acts for a `case` input: one user of each role."""
    match role:
        case "Admin":
            return "Carol"
        case "Member":
            return "Alice"
        case "Viewer":
            return "Dave"
        case _:
            assert_never(role)


def other_user(u: User) -> User:
    """A member other than `u`, who can hold a slot."""
    return "Bob" if u == "Alice" else "Alice"


# ---------- the service ----------

APP = Path(__file__).resolve().parent / "app" / "server.py"


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Service:
    def __init__(self) -> None:
        self.port = free_port()
        self.proc = subprocess.Popen([sys.executable, str(APP), str(self.port)], stdout=subprocess.PIPE, text=True,
                                     env=os.environ.copy())
        if self.proc.stdout is None or self.proc.stdout.readline().strip() != "ready":
            raise RuntimeError("the service did not start")

    def call(self, method: str, path: str, user: User | None = None, body: object = None) -> tuple[int, object]:
        data = None if body is None else json.dumps(body).encode()
        req = urllib.request.Request(f"http://127.0.0.1:{self.port}{path}", data=data, method=method)
        req.add_header("Content-Type", "application/json")
        if user is not None:
            req.add_header("X-User", user_name(user))
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                raw = resp.read()
                return resp.status, json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            return e.code, None

    def reset(self) -> None:
        self.call("POST", "/test/reset")

    def reserve(self, u: User, r: Room, t: Time) -> int:
        return self.call("POST", "/reservations", u, {"room": room_id(r), "slot": slot_id(t)})[0]

    def cancel(self, u: User, r: Room, t: Time) -> int:
        return self.call("DELETE", f"/reservations/{room_id(r)}/{slot_id(t)}", u)[0]

    def table(self) -> list[list[object]]:
        """The spec's `table`: every (room, time) and who holds it."""
        _, listing = self.call("GET", "/reservations")
        held = {(b["room"], b["slot"]): b["owner"] for b in listing} if isinstance(listing, list) else {}
        rows: list[list[object]] = []
        for r in ("R1", "R2"):
            for t in ("Morning", "Afternoon"):
                owner = held.get((room_id(r), slot_id(t)))
                holder: object = "Nobody" if owner is None else Holder(tag="By", value=user_of(owner))
                rows.append([[r, t], holder])
        return rows


# ---------- the protocol ----------

class Observation(TypedDict):
    table: list[list[object]]
    last: "Literal['NoRequest'] | Did"


class Reply(TypedDict):
    observation: NotRequired[object]
    error: NotRequired[str]


def case(svc: Service, role: Role, op: Op, slot: Slot) -> "Result | Unmapped":
    svc.reset()
    u, r, t = acting_user(role), "R1", "Morning"
    match slot:
        case "Free":
            pass
        case "MineTaken":
            svc.reserve(u, r, t)
        case "OthersTaken":
            svc.reserve(other_user(u), r, t)
        case _:
            assert_never(slot)
    match op:
        case "Reserve":
            return result_of(svc.reserve(u, r, t))
        case "Cancel":
            return result_of(svc.cancel(u, r, t))
        case _:
            assert_never(op)


def step(svc: Service, action: str, args: dict[str, str]) -> Observation:
    match action:
        case "init":
            svc.reset()
            return Observation(table=svc.table(), last="NoRequest")
        case "reserve" | "cancel":
            u, r, t = parse_user(args["u"]), parse_room(args["r"]), parse_time(args["t"])
            status = svc.reserve(u, r, t) if action == "reserve" else svc.cancel(u, r, t)
            return Observation(table=svc.table(), last=Did(tag="Did", value=result_of(status)))
        case _:
            raise ValueError(f"unknown action {action!r}")


def main() -> None:
    svc = Service()
    try:
        for line in sys.stdin:
            msg = json.loads(line)
            reply: Reply
            try:
                match msg["type"]:
                    case "reset":
                        svc.reset()
                        reply = {}
                    case "step":
                        reply = {"observation": step(svc, msg["action"], msg["args"])}
                    case "case":
                        i = msg["input"]
                        reply = {"observation": case(svc, i["role"], i["op"], i["slot"])}
                    case kind:
                        reply = {"error": f"unknown message type {kind!r}"}
            except Exception as e:  # noqa: BLE001 - reported to trs as the adapter's error
                reply = {"error": f"{type(e).__name__}: {e}"}
            print(json.dumps(reply), flush=True)
    finally:
        svc.proc.terminate()
        svc.proc.wait()


if __name__ == "__main__":
    main()
