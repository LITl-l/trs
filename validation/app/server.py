"""Room booking service (the implementation under test). Standard library only.

    python3 server.py PORT

HTTP API:
    POST   /reservations              {"room": "room-1", "slot": "am"}   201 / 409 / 403 / 401
    DELETE /reservations/ROOM/SLOT                                       204 / 404 / 403 / 401
    GET    /reservations                                                 200 [{"room", "slot", "owner"}]
    POST   /test/reset                                                   204 (test-only)

The caller names themselves in the X-User header. Requests are served one at a time.

BOOKING_BUGS (comma-separated) injects realistic bugs, for checking that trs finds them:
    double-book         reserving checks only the caller's own booking, so another's booking is overwritten
    member-cancels-any  cancelling skips the owner check for members
    viewer-reserves     the viewer check covers cancelling only
    admin-blocked       the owner check applies to admins too
    cancel-keeps        cancelling answers 204 but keeps the booking
    last-cell           a booking of room-2 pm is stored as room-2 am (an off-by-one in the slot index)
    reuse-after-cancel  a cancelled slot stays reserved for its old owner: others get 409
"""

import json
import os
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer

USERS = {"alice": "member", "bob": "member", "carol": "admin", "dave": "viewer"}
ROOMS = ["room-1", "room-2"]
SLOTS = ["am", "pm"]
BUGS = set(filter(None, os.environ.get("BOOKING_BUGS", "").split(",")))

bookings: dict[tuple[str, str], str] = {}   # (room, slot) -> owner
released: dict[tuple[str, str], str] = {}   # reuse-after-cancel: who held a cancelled slot


def cell(room: str, slot: str) -> tuple[str, str]:
    i = SLOTS.index(slot)
    if "last-cell" in BUGS and room == ROOMS[-1]:
        i = max(i - 1, 0)
    return room, SLOTS[i]


def reserve(user: str, room: str, slot: str) -> int:
    role = USERS[user]
    if role == "viewer" and "viewer-reserves" not in BUGS:
        return 403
    key = cell(room, slot)
    holder = bookings.get(key)
    if holder is not None and (holder == user or "double-book" not in BUGS):
        return 409
    if "reuse-after-cancel" in BUGS and released.get(key, user) != user:
        return 409
    bookings[key] = user
    return 201


def cancel(user: str, room: str, slot: str) -> int:
    role = USERS[user]
    if role == "viewer":
        return 403
    key = cell(room, slot)
    holder = bookings.get(key)
    if holder is None:
        return 404
    owner_check = role == "member" and "member-cancels-any" not in BUGS or role == "admin" and "admin-blocked" in BUGS
    if holder != user and owner_check:
        return 403
    if "cancel-keeps" not in BUGS:
        del bookings[key]
        released[key] = holder
    return 204


class Handler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: object) -> None:  # quiet: stdout and stderr belong to the caller
        pass

    def reply(self, status: int, body: object = None) -> None:
        data = b"" if body is None else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def user(self) -> str | None:
        name = self.headers.get("X-User")
        return name if name in USERS else None

    def do_GET(self) -> None:
        if self.path != "/reservations":
            return self.reply(404)
        self.reply(200, [{"room": r, "slot": s, "owner": o} for (r, s), o in sorted(bookings.items())])

    def do_POST(self) -> None:
        if self.path == "/test/reset":
            bookings.clear()
            released.clear()
            return self.reply(204)
        if self.path != "/reservations":
            return self.reply(404)
        user = self.user()
        if user is None:
            return self.reply(401)
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", "0"))) or b"{}")
        if body.get("room") not in ROOMS or body.get("slot") not in SLOTS:
            return self.reply(400)
        status = reserve(user, body["room"], body["slot"])
        self.reply(status, {"room": body["room"], "slot": body["slot"], "owner": user} if status == 201 else None)

    def do_DELETE(self) -> None:
        parts = self.path.strip("/").split("/")
        if len(parts) != 3 or parts[0] != "reservations" or parts[1] not in ROOMS or parts[2] not in SLOTS:
            return self.reply(404)
        user = self.user()
        if user is None:
            return self.reply(401)
        self.reply(cancel(user, parts[1], parts[2]))


if __name__ == "__main__":
    server = HTTPServer(("127.0.0.1", int(sys.argv[1])), Handler)
    print("ready", flush=True)
    server.serve_forever()
