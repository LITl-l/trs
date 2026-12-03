import sys

import pytest

from trs.adapter import Adapter, AdapterError


def test_case_and_steps_round_trip(settings_adapter):
    with Adapter(settings_adapter()) as ad:
        assert ad.case({"role": "Viewer", "op": "Add", "net": "NetOk"}) == "Rejected"
        ad.reset()
        assert ad.step("init", {"r": "Admin", "o": "Change"}) == {"ui": "Editing", "draft": "Empty", "saved": False}
        assert ad.step("edit", {}) == {"ui": "Editing", "draft": "Edited", "saved": False}


def test_adapter_error_reply_is_raised():
    script = "import sys, json; sys.stdin.readline(); print(json.dumps({'error': 'boom'}), flush=True)"
    with Adapter([sys.executable, "-c", script]) as ad, pytest.raises(AdapterError, match="boom"):
        ad.reset()


def test_non_json_reply_is_raised():
    script = "import sys; sys.stdin.readline(); print('hello', flush=True)"
    with Adapter([sys.executable, "-c", script]) as ad, pytest.raises(AdapterError, match="not JSON"):
        ad.reset()


def test_adapter_that_exits_is_raised():
    with Adapter([sys.executable, "-c", "pass"]) as ad, pytest.raises(AdapterError, match="exited"):
        ad.reset()


def test_silent_adapter_times_out():
    with Adapter([sys.executable, "-c", "import time; time.sleep(30)"], timeout=0.5) as ad, \
            pytest.raises(AdapterError, match="did not answer"):
        ad.reset()


def test_missing_command_is_an_adapter_error():
    with pytest.raises(AdapterError, match="cannot start"):
        Adapter(["/nonexistent/trs-adapter"])


def test_empty_command_is_an_adapter_error():
    with pytest.raises(AdapterError, match="empty"):
        Adapter([])
