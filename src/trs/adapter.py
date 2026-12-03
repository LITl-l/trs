"""The adapter process: JSON Lines over stdio (README: adapter protocol). It never receives expected values."""

import json
import os
import select
import subprocess
from typing import Any


class AdapterError(Exception):
    """The adapter could not be started, broke the protocol, reported an error or stopped answering."""


class Adapter:
    def __init__(self, cmd: list[str], timeout: float = 10.0):
        if not cmd:
            raise AdapterError("empty adapter command")
        self.cmd, self.timeout = cmd, timeout
        try:
            # Unbuffered bytes: select() on the fd must not miss lines hidden in a Python-side buffer.
            self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, bufsize=0)
        except OSError as e:
            raise AdapterError(f"cannot start adapter {cmd!r}: {e}") from None
        self._buf = b""

    def __enter__(self) -> "Adapter":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        try:
            self.proc.stdin.close()  # EOF tells a well-behaved adapter to exit
        except BrokenPipeError:
            pass
        try:
            self.proc.wait(timeout=self.timeout)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.proc.stdout.close()

    def _readline(self) -> bytes:
        fd = self.proc.stdout.fileno()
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

    def request(self, msg: dict) -> dict:
        try:
            self.proc.stdin.write((json.dumps(msg, ensure_ascii=False) + "\n").encode("utf-8"))
            self.proc.stdin.flush()
        except BrokenPipeError:
            raise AdapterError(f"adapter exited (code {self.proc.poll()}) before reading {msg['type']!r}") from None
        raw = self._readline()
        try:
            reply = json.loads(raw)
        except json.JSONDecodeError:
            raise AdapterError(f"adapter sent a line that is not JSON: {raw[:200]!r}") from None
        if not isinstance(reply, dict):
            raise AdapterError(f"adapter reply is not a JSON object: {raw[:200]!r}")
        if "error" in reply:
            raise AdapterError(f"adapter reported an error for {msg['type']!r}: {reply['error']}")
        return reply

    @staticmethod
    def _observation(reply: dict) -> Any:
        if "observation" not in reply:
            raise AdapterError(f"adapter reply has no observation: {reply}")
        return reply["observation"]

    def reset(self) -> None:
        self.request({"type": "reset"})

    def step(self, action: str, args: dict) -> Any:
        return self._observation(self.request({"type": "step", "action": action, "args": args}))

    def case(self, input: Any) -> Any:
        return self._observation(self.request({"type": "case", "input": input}))
