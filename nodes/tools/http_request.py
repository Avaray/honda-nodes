"""
"HTTP Request" - Schema V3 node definition.

Performs a GET or POST request and returns the response body and
status code. HTTP error statuses (4xx/5xx) are returned as data
(status + body) instead of raising, so pipelines can branch on them;
only transport-level failures (DNS, connection refused, timeout)
raise.
"""

import urllib.error
import urllib.request

from comfy_api.latest import io


class HondaHttpRequest(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_HttpRequest",
            display_name="🛠️ HTTP Request",
            category="⚡️ Honda Nodes/🛠️ Tools",
            description="Performs an HTTP GET/POST request and returns the response body and status code.",
            inputs=[
                io.String.Input(
                    "url",
                    default="",
                    display_name="URL",
                    tooltip="Absolute URL to request (http:// or https://).",
                ),
                io.Combo.Input(
                    "method",
                    options=["GET", "POST"],
                    default="GET",
                    display_name="Method",
                ),
                io.String.Input(
                    "body",
                    default="",
                    multiline=True,
                    display_name="Body",
                    tooltip="Request body sent with POST requests (ignored for GET).",
                ),
                io.String.Input(
                    "content_type",
                    default="application/json",
                    display_name="Content-Type",
                    tooltip="Content-Type header sent with POST requests.",
                ),
                io.Int.Input(
                    "timeout",
                    default=30,
                    min=1,
                    max=300,
                    display_name="Timeout (s)",
                    tooltip="Request timeout in seconds.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Body"),
                io.Int.Output(display_name="Status"),
            ],
        )

    @classmethod
    def execute(
        cls,
        url: str,
        method: str = "GET",
        body: str = "",
        content_type: str = "application/json",
        timeout: int = 30,
    ) -> io.NodeOutput:
        url = (url or "").strip()
        if not url:
            raise ValueError("URL is empty. Please provide a valid URL.")

        data = None
        headers = {}
        if (method or "GET").upper() == "POST":
            data = (body or "").encode("utf-8")
            headers["Content-Type"] = content_type or "application/json"

        req = urllib.request.Request(url, data=data, headers=headers, method=(method or "GET").upper())
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                text = resp.read().decode("utf-8", errors="replace")
                return io.NodeOutput(text, int(resp.status))
        except urllib.error.HTTPError as e:
            # 4xx/5xx are data for the pipeline, not execution failures.
            detail = e.read().decode("utf-8", errors="replace") if e.fp else ""
            return io.NodeOutput(detail, int(e.code))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            raise RuntimeError(f"HTTP request failed ({url}): {e}") from e
