"""The adapter process: JSON Lines over stdio (README: adapter protocol). It never receives expected values."""

import json
import os
import select
import subprocess
from typing import IO

from trs.jsondata import Json, JsonObject

# The JSON Lines protocol below and its value encoding (README). Semver: a major bump breaks existing adapters.
PROTOCOL_VERSION = "1.0.0"


class AdapterError(Exception):
    """The adapter could not be started, broke the protocol, reported an error or stopped answering."""


class Adapter:
    def __init__(self, cmd: list[str], timeout: float = 10.0) -> None:
        if not cmd:
            raise AdapterError("empty adapter command")
        self.cmd, self.timeout = cmd, timeout
        try:
            # Unbuffered bytes: select() on the fd must not miss lines hidden in a Python-side buffer.
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        except OSError as e:
            raise AdapterError(f"cannot start adapter {cmd!r}: {e}") from None
        if self.proc.stdin is None or self.proc.stdout is None:  # PIPE always gives both; the stubs cannot say so
            raise AdapterError(f"cannot open pipes to adapter {cmd!r}")
        self._stdin: IO[bytes] = self.proc.stdin
        self._stdout: IO[bytes] = self.proc.stdout
        self._buf = b""

    def __enter__(self) -> "Adapter":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        try:
            self._stdin.close()  # EOF tells a well-behaved adapter to exit
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self._stdout.close()

    def _readline(self) -> bytes:
        fd = self._stdout.fileno()
        while b"\n" not in self._buf:
            ready, _, _ = select.select([fd], [], [], self.timeout)
            if not ready:
                raise AdapterError(f"adapter did not answer within {self.timeout}s")
            chunk = os.read(fd, 65536)
            if not chunk:
                raise AdapterError(f"adapter exited (code {self.proc.poll()}) before answering")
            self._buf += chunk
        line, _, self._buf = self._buf.partition(b"\n")
        return line

    def request(self, msg: JsonObject) -> JsonObject:
        try:
            self._stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            self._stdin.flush()
        except BrokenPipeError:
            raise AdapterError(f"adapter exited (code {self.proc.poll()}) before reading {msg['type']!r}") from None
        raw = self._readline()
        try:
            reply: Json = json.loads(raw)
        except json.JSONDecodeError:
            raise AdapterError(f"adapter sent a line that is not JSON: {raw[:200]!r}") from None
        if not isinstance(reply, dict):
            raise AdapterError(f"adapter reply is not a JSON object: {raw[:200]!r}")
        if "error" in reply:
            raise AdapterError(f"adapter reported an error for {msg['type']!r}: {reply['error']}")
        return reply

    @staticmethod
    def _observation(reply: JsonObject) -> Json:
        if "observation" not in reply:
            raise AdapterError(f"adapter reply has no observation: {reply}")
        return reply["observation"]

    def reset(self) -> None:
        self.request({"type": "reset"})

    def step(self, action: str, args: JsonObject) -> Json:
        return self._observation(self.request({"type": "step", "action": action, "args": args}))

    def case(self, input: Json) -> Json:
        return self._observation(self.request({"type": "case", "input": input}))
