from comfy_api.latest import io


class HondaPrintToConsole(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_PrintToConsole",
            display_name="🛠️ Print to Console",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Prints a value to the ComfyUI server console. Useful for debugging workflows.",
            is_output_node=True,
            inputs=[
                io.String.Input(
                    "value",
                    multiline=True,
                    force_input=True,
                    display_name="Value",
                    tooltip="The text to print to the server console.",
                ),
                io.String.Input(
                    "label",
                    default="",
                    display_name="Label",
                    tooltip="Optional label prepended to the output, e.g. '[DEBUG]'.",
                ),
                io.Boolean.Input(
                    "enabled",
                    default=True,
                    display_name="Enabled",
                    tooltip="When disabled, this node does nothing.",
                ),
                io.String.Input(
                    "log_file_path",
                    default="",
                    display_name="Log File Path",
                    tooltip="Optional file to also append each printed line to (created if needed).",
                ),
            ],
            outputs=[],
        )

    @classmethod
    def execute(cls, value: str, label: str = "", enabled: bool = True, log_file_path: str = "") -> io.NodeOutput:
        if enabled:
            line = f"[Honda] {label}: {value}" if label else f"[Honda] {value}"
            print(line)
            log_path = (log_file_path or "").strip()
            if log_path:
                import os

                parent = os.path.dirname(os.path.abspath(log_path))
                os.makedirs(parent, exist_ok=True)
                with open(log_path, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
        return io.NodeOutput()

    @classmethod
    def fingerprint_inputs(cls, **kwargs):
        return float("nan")
