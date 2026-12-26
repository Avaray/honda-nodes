"""
"Batch ID" - Schema V3 node definition.

Generates one identifier per workflow run, e.g. "20261226-205312-a3f9",
optionally prefixed. Feed it into a save node's filename input so every
file produced by the same run shares the same ID in its name, while the
save node's own counter keeps the individual files apart.
"""

import secrets
from datetime import datetime

from comfy_api.latest import io


def make_batch_id(prefix: str = "", now: datetime | None = None, suffix: str | None = None) -> str:
    """Build a batch ID like "20261226-205312-a3f9", with an optional prefix."""
    stamp = (now or datetime.now()).strftime("%Y%m%d-%H%M%S")
    batch_id = f"{stamp}-{suffix or secrets.token_hex(2)}"
    prefix = (prefix or "").strip().strip("_-")
    return f"{prefix}_{batch_id}" if prefix else batch_id


class HondaBatchID(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_BatchID",
            display_name="🛠️ Batch ID",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Generates a fresh run identifier on every execution, e.g. 20261226-205312-a3f9. Connect it to a save node's filename input so all files from one run share the same ID.",
            inputs=[
                io.String.Input(
                    "prefix",
                    default="",
                    display_name="Prefix",
                    tooltip="Optional text put before the ID, joined with an underscore, e.g. 'stylo-mono-sft' gives 'stylo-mono-sft_20261226-205312-a3f9'.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Batch ID"),
            ],
        )

    @classmethod
    def execute(cls, prefix: str = "") -> io.NodeOutput:
        return io.NodeOutput(make_batch_id(prefix))

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        # A new ID on every run: never serve this node from the cache,
        # otherwise every run would reuse the first run's ID.
        return float("nan")
