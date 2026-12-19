"""Test harness for Honda Nodes.

The node modules import ``comfy_api.latest``, ``folder_paths``, ``server``
and ``aiohttp`` at import time. This conftest installs lightweight stubs for
all of them *before* the package is loaded, so ``execute()`` methods (plain
classmethods over plain Python values) can be unit-tested without a running
ComfyUI. The stub ``io`` records schema definitions, which the schema
sanity tests in ``test_schema.py`` inspect.

``torch`` is used for real when available (ComfyUI venv / CI); a minimal
fake tensor is installed otherwise so image-node imports still succeed.
"""

import importlib
import importlib.util
import sys
import tempfile
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
# importlib import mode does not put tests/ on sys.path; test modules do
# ``from conftest import mod``.
sys.path.insert(0, str(Path(__file__).resolve().parent))

# --------------------------------------------------------------------------
# torch fallback (only when real torch is unavailable)
# --------------------------------------------------------------------------
try:
    import torch  # noqa: F401
except ImportError:  # pragma: no cover - exercised only without torch
    import numpy as np

    class FakeTensor:
        def __init__(self, arr):
            self._arr = np.asarray(arr)

        @property
        def shape(self):
            return self._arr.shape

        def cpu(self):
            return self

        def numpy(self):
            return self._arr

        def clone(self):
            return FakeTensor(self._arr.copy())

        def __getitem__(self, key):
            if key == (None,):
                return FakeTensor(self._arr[None, ...])
            return FakeTensor(self._arr[key])

        def __iter__(self):
            return (FakeTensor(row) for row in self._arr)

        def __len__(self):
            return len(self._arr)

    _fake_torch = types.ModuleType("torch")
    _fake_torch.Tensor = FakeTensor
    _fake_torch.from_numpy = FakeTensor
    _fake_torch.zeros = lambda *shape: FakeTensor(np.zeros(shape, dtype=np.float32))
    sys.modules["torch"] = _fake_torch

import torch  # noqa: E402

# --------------------------------------------------------------------------
# comfy_api.latest stub with recording io
# --------------------------------------------------------------------------


class _Rec:
    """Recording stand-in for io.*.Input / io.*.Output constructions."""

    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        if args and isinstance(args[0], str):
            self.id = args[0]
        else:
            self.id = kwargs.get("id")


class _Schema:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.__dict__.update(kwargs)


class _NodeOutput:
    def __init__(self, *args, **kwargs):
        self.args = args
        self.kwargs = kwargs
        self.ui = kwargs.get("ui")
        self.block_execution = kwargs.get("block_execution")


def _io_type(name):
    return type(name, (), {"Input": _Rec, "Output": _Rec, "Type": object})


class _CustomType:
    def __init__(self, io_type):
        self.io_type = io_type
        self.Input = _Rec
        self.Output = _Rec


io = types.SimpleNamespace()
for _name in (
    "String", "Int", "Float", "Boolean", "Combo", "Image", "Mask", "Array",
    "Latent", "Conditioning", "Model", "VAE", "CLIP",
):
    setattr(io, _name, _io_type(_name))
io.Custom = _CustomType
io.Autogrow = types.SimpleNamespace(TemplateNames=_Rec, TemplatePrefix=_Rec, Input=_Rec)
io.Schema = _Schema
io.NodeOutput = _NodeOutput
io.ComfyNode = type("ComfyNode", (), {})
io.Hidden = types.SimpleNamespace(
    unique_id="unique_id", prompt="prompt", extra_pnginfo="extra_pnginfo",
    dynprompt="dynprompt", auth_token_comfy_org="auth_token_comfy_org",
    api_key_comfy_org="api_key_comfy_org",
)
io.MatchType = types.SimpleNamespace(Template=_Rec, Input=_Rec, Output=_Rec)
io.MultiType = types.SimpleNamespace(Input=_Rec)
io.DynamicCombo = types.SimpleNamespace(Input=_Rec, Option=_Rec)
io.ControlAfterGenerate = types.SimpleNamespace(
    fixed="fixed", increment="increment", decrement="decrement", randomize="randomize"
)
io.NumberDisplay = types.SimpleNamespace(number="number", slider="slider")


class _AnyFn:
    def __init__(self, *a, **k):
        self.args, self.kwargs = a, k


ui = types.SimpleNamespace(
    PreviewText=lambda v: {"text": (v,)},
    PreviewImage=lambda *a, **k: {"images": []},
    PreviewMask=lambda *a, **k: {"images": []},
    PreviewAudio=lambda *a, **k: {"audio": []},
    ImageSaveHelper=types.SimpleNamespace(
        get_save_images_ui=_AnyFn, get_save_animated_png_ui=_AnyFn,
        get_save_animated_webp_ui=_AnyFn,
    ),
    AudioSaveHelper=types.SimpleNamespace(get_save_audio_ui=_AnyFn),
)


class ComfyExtension:
    async def get_node_list(self):
        return []


_latest = types.ModuleType("comfy_api.latest")
_latest.io = io
_latest.ui = ui
_latest.ComfyExtension = ComfyExtension
_comfy_api = types.ModuleType("comfy_api")
_comfy_api.latest = _latest
sys.modules.setdefault("comfy_api", _comfy_api)
sys.modules["comfy_api.latest"] = _latest

# --------------------------------------------------------------------------
# folder_paths stub (temp dirs, mutable for tests)
# --------------------------------------------------------------------------
_base_tmp = Path(tempfile.mkdtemp(prefix="honda_test_"))
DIRS = {
    "input": _base_tmp / "input",
    "output": _base_tmp / "output",
    "temp": _base_tmp / "temp",
    "base": _base_tmp / "base",
}
for _d in DIRS.values():
    _d.mkdir(parents=True, exist_ok=True)

folder_paths = types.ModuleType("folder_paths")
folder_paths.base_path = str(DIRS["base"])
folder_paths.get_input_directory = lambda: str(DIRS["input"])
folder_paths.get_output_directory = lambda: str(DIRS["output"])
folder_paths.get_temp_directory = lambda: str(DIRS["temp"])


def _get_folder_paths(name):
    return [str(DIRS[name])] if name in DIRS else []


folder_paths.get_folder_paths = _get_folder_paths


def _get_annotated_filepath(name):
    rel = name[len("input/"):] if name.startswith("input/") else name
    return str(DIRS["input"] / rel)


folder_paths.get_annotated_filepath = _get_annotated_filepath
sys.modules["folder_paths"] = folder_paths

# --------------------------------------------------------------------------
# server / aiohttp stubs (download_files registers routes at import time)
# --------------------------------------------------------------------------


class _Routes:
    def post(self, _path):
        def deco(fn):
            return fn

        return deco


class _PromptServer:
    class instance:
        routes = _Routes()


_server = types.ModuleType("server")
_server.PromptServer = _PromptServer
sys.modules.setdefault("server", _server)

try:
    import aiohttp  # noqa: F401
except ImportError:  # pragma: no cover
    _aiohttp = types.ModuleType("aiohttp")
    _web = types.ModuleType("aiohttp.web")
    _web.json_response = lambda *a, **k: (a, k)
    _aiohttp.web = _web
    sys.modules["aiohttp"] = _aiohttp
    sys.modules["aiohttp.web"] = _web

# --------------------------------------------------------------------------
# nodes stub: only LoadImage is imported by honda-nodes (load_image.py)
# --------------------------------------------------------------------------
_nodes_mod = types.ModuleType("nodes")


class _LoadImage:
    def load_image(self, image):
        import numpy as np
        from PIL import Image, ImageOps

        path = folder_paths.get_annotated_filepath(image)
        img = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        arr = np.array(img).astype(np.float32) / 255.0
        tensor = torch.from_numpy(arr).clone()[None,]
        mask = torch.from_numpy(np.zeros(arr.shape[:2], dtype=np.float32))[None,]
        return tensor, mask


_nodes_mod.LoadImage = _LoadImage
sys.modules.setdefault("nodes", _nodes_mod)

# --------------------------------------------------------------------------
# load the package under a synthetic name (repo dir is not a valid identifier)
# --------------------------------------------------------------------------
_spec = importlib.util.spec_from_file_location(
    "honda_pkg", ROOT / "__init__.py", submodule_search_locations=[str(ROOT)]
)
pkg = importlib.util.module_from_spec(_spec)
sys.modules["honda_pkg"] = pkg
_spec.loader.exec_module(pkg)


def mod(path):
    """Import a submodule by dotted path under the synthetic package."""
    return importlib.import_module(f"honda_pkg.{path}")


@pytest.fixture(scope="session")
def honda():
    return pkg


@pytest.fixture()
def unbox():
    """Unpack a stub io.NodeOutput into its positional values tuple."""

    def _unbox(node_output):
        return node_output.args

    return _unbox


@pytest.fixture()
def comfy_dirs():
    """Access the stub folder_paths directories (created per session)."""
    return folder_paths
