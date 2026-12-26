"""Unit tests for nodes/tools/batch_id.py."""

import math
import re
from datetime import datetime

from conftest import mod

batch_id = mod("nodes.tools.batch_id")

NOW = datetime(2026, 12, 26, 20, 53, 12)


def test_make_batch_id_format():
    assert batch_id.make_batch_id(now=NOW, suffix="a3f9") == "20261226-205312-a3f9"


def test_make_batch_id_prefix():
    assert batch_id.make_batch_id("stylo-mono-sft", now=NOW, suffix="a3f9") == "stylo-mono-sft_20261226-205312-a3f9"
    # Stray separators around the prefix do not double up.
    assert batch_id.make_batch_id(" stylo_ ", now=NOW, suffix="a3f9") == "stylo_20261226-205312-a3f9"


def test_execute_generates_fresh_id():
    first = batch_id.HondaBatchID.execute("run").args[0]
    assert re.fullmatch(r"run_\d{8}-\d{6}-[0-9a-f]{4}", first)


def test_fingerprint_busts_cache():
    # NaN never equals itself, so ComfyUI re-executes the node every run
    # instead of reusing the first run's ID from the cache.
    assert math.isnan(batch_id.HondaBatchID.fingerprint_inputs(prefix="run"))
