"""Schema/registration sanity tests for all registered node classes.

These pin the V3 contract mechanically: every class returned by the
extension entrypoint must define a schema whose inputs match its
execute() signature, with unique Honda_* node ids. This is the class of
drift that otherwise only surfaces as a frontend/runtime error.
"""

import asyncio
import inspect

from conftest import io as stub_io


def _node_classes(honda):
    ext = asyncio.run(honda.comfy_entrypoint())
    return asyncio.run(ext.get_node_list())


def test_entrypoint_registers_all_nodes(honda):
    classes = _node_classes(honda)
    assert len(classes) == 62
    for cls in classes:
        assert issubclass(cls, stub_io.ComfyNode), cls.__name__


def test_node_ids_unique_and_prefixed(honda):
    ids = [cls.define_schema().kwargs["node_id"] for cls in _node_classes(honda)]
    assert len(ids) == len(set(ids))
    assert all(i.startswith("Honda_") for i in ids)


def test_schema_inputs_match_execute_signatures(honda):
    problems = []
    for cls in _node_classes(honda):
        schema = cls.define_schema()
        input_ids = [getattr(i, "id", None) for i in schema.kwargs.get("inputs", [])]
        params = inspect.signature(cls.execute).parameters
        has_kwargs = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        param_names = [n for n in params if n not in ("cls", "self", "kwargs")]
        for inp in input_ids:
            if inp is not None and inp not in param_names and not has_kwargs:
                problems.append(f"{cls.__name__}: schema input {inp!r} missing from execute()")
        for name in param_names:
            if name not in input_ids and params[name].default is inspect.Parameter.empty:
                problems.append(f"{cls.__name__}: required execute() param {name!r} not in schema")
    assert problems == []


def test_mutating_nodes_are_output_nodes(honda):
    # Decided in audit follow-up: fs mutators + Write Metadata must run even
    # when their output is not connected downstream (ComfyUI pruning).
    by_id = {}
    for cls in _node_classes(honda):
        by_id[cls.define_schema().kwargs["node_id"]] = cls
    for nid in (
        "Honda_CreateDirectory", "Honda_DeleteDirectory", "Honda_DeleteFile",
        "Honda_MoveFile", "Honda_RenameFile", "Honda_WriteMetadata",
    ):
        schema = by_id[nid].define_schema()
        assert schema.kwargs.get("is_output_node") is True, nid
