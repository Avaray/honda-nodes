"""
"Watch Folder" - Schema V3 node definition.

Lists files in a directory (optionally recursively). The node is
cache-busted by fingerprint_inputs(): it re-executes only when the
directory signature (names, sizes, modification times) changes, which
makes it usable as a polling trigger in automation workflows.
"""

import fnmatch
import hashlib
import os

from comfy_api.latest import io


def _list_matching(directory: str, file_filter: str, include_subdirs: bool) -> list[str]:
    directory = (directory or "").strip()
    file_filter = (file_filter or "*").strip()
    matched: list[str] = []
    if not directory or not os.path.isdir(directory):
        return matched
    if include_subdirs:
        for root, dirs, files in os.walk(directory):
            dirs.sort()
            for name in sorted(files):
                if fnmatch.fnmatch(name, file_filter):
                    matched.append(os.path.join(root, name))
    else:
        for entry in sorted(os.scandir(directory), key=lambda e: e.name):
            if entry.is_file() and fnmatch.fnmatch(entry.name, file_filter):
                matched.append(entry.path)
    return matched


def _signature(directory: str, file_filter: str, include_subdirs: bool) -> str:
    directory = (directory or "").strip()
    h = hashlib.sha256()
    h.update(f"{directory}|{file_filter}|{include_subdirs}".encode())
    for path in _list_matching(directory, file_filter, include_subdirs):
        try:
            st = os.stat(path)
            h.update(f"{path}:{st.st_size}:{st.st_mtime_ns}\n".encode())
        except OSError:
            h.update(f"{path}:missing\n".encode())
    return h.hexdigest()


class HondaWatchFolder(io.ComfyNode):
    @classmethod
    def define_schema(cls) -> io.Schema:
        return io.Schema(
            node_id="Honda_WatchFolder",
            display_name="📂 Watch Folder",
            category="⚡️ Honda Nodes/📂 File System",
            description="Lists matching files in a folder; re-runs automatically when the folder contents change.",
            inputs=[
                io.String.Input(
                    "directory",
                    default="",
                    display_name="Directory",
                    tooltip="Absolute path to the directory to watch.",
                ),
                io.String.Input(
                    "file_filter",
                    default="*",
                    display_name="Filter",
                    tooltip="Glob pattern to filter files (e.g., *.png).",
                ),
                io.Boolean.Input(
                    "include_subdirs",
                    default=False,
                    display_name="Include Subdirs",
                    tooltip="If enabled, also lists matching files in subdirectories.",
                ),
            ],
            outputs=[
                io.String.Output(display_name="Files"),
                io.Int.Output(display_name="Count"),
            ],
        )

    @classmethod
    def fingerprint_inputs(cls, directory: str = "", file_filter: str = "*", include_subdirs: bool = False, **kwargs) -> str:
        return _signature(directory, file_filter, include_subdirs)

    @classmethod
    def execute(cls, directory: str, file_filter: str = "*", include_subdirs: bool = False) -> io.NodeOutput:
        files = _list_matching(directory, file_filter, include_subdirs)
        return io.NodeOutput("\n".join(files), len(files))
