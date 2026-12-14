"""JSON encode/decode and JSON Schema for frozen dataclass contracts.

No pydantic. Nested dataclasses, tuples, optionals, and Literal unions.
"""

from __future__ import annotations

import dataclasses
from types import UnionType
from typing import Any, Literal, Mapping, Union, get_args, get_origin, get_type_hints

_PRIMS = (str, int, float, bool, type(None))


def to_jsonable(value: Any) -> Any:
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: to_jsonable(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, Mapping):
        return {str(k): to_jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_jsonable(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(to_jsonable(item) for item in value)
    raise TypeError(f"cannot JSON-encode {type(value).__name__}")


def from_jsonable(cls: Any, data: Any) -> Any:
    return _convert(cls, data)


def _convert(tp: Any, data: Any) -> Any:
    origin = get_origin(tp)
    if tp is Any:
        return data
    if origin is Literal:
        allowed = get_args(tp)
        if data not in allowed:
            raise ValueError(f"{data!r} is not one of {allowed}")
        return data
    if origin in (Union, UnionType) or isinstance(tp, UnionType):
        args = [a for a in get_args(tp) if a is not type(None)]
        if data is None and type(None) in get_args(tp):
            return None
        last_err: Exception | None = None
        for arg in args:
            try:
                return _convert(arg, data)
            except (TypeError, ValueError, KeyError) as exc:
                last_err = exc
        raise ValueError(f"could not convert {data!r} to {tp}") from last_err
    if origin in (list, tuple):
        inner = get_args(tp)[0] if get_args(tp) else Any
        if not isinstance(data, (list, tuple)):
            raise TypeError(f"expected list for {tp}, got {type(data).__name__}")
        items = [_convert(inner, item) for item in data]
        return tuple(items) if origin is tuple else list(items)
    if origin in (dict, Mapping):
        key_t, val_t = (get_args(tp) + (str, Any))[:2]
        if not isinstance(data, Mapping):
            raise TypeError(f"expected object for {tp}")
        out = {}
        for key, val in data.items():
            out[_convert(key_t, key)] = _convert(val_t, val)
        return out
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        if not isinstance(data, Mapping):
            raise TypeError(f"expected object for {tp.__name__}")
        hints = get_type_hints(tp)
        kwargs: dict[str, Any] = {}
        for field in dataclasses.fields(tp):
            ftype = hints.get(field.name, field.type)
            if field.name in data:
                kwargs[field.name] = _convert(ftype, data[field.name])
            elif field.default is not dataclasses.MISSING:
                continue
            elif field.default_factory is not dataclasses.MISSING:  # type: ignore[misc]
                continue
            elif _is_optional(ftype):
                kwargs[field.name] = None
            else:
                raise ValueError(f"missing field {field.name!r} for {tp.__name__}")
        return tp(**kwargs)
    if tp in _PRIMS or tp is int or tp is float or tp is str or tp is bool:
        if data is None:
            raise TypeError(f"expected {tp}, got None")
        if tp is float:
            return float(data)
        if tp is int and not isinstance(data, bool):
            return int(data)
        if tp is str:
            return str(data)
        if tp is bool:
            return bool(data)
        return data
    if origin is None and isinstance(data, tp):
        return data
    raise TypeError(f"cannot convert {type(data).__name__} to {tp}")


def _is_optional(tp: Any) -> bool:
    origin = get_origin(tp)
    if origin in (Union, UnionType) or isinstance(tp, UnionType):
        return type(None) in get_args(tp)
    return False


def json_schema(cls: Any, *, title: str | None = None) -> dict[str, Any]:
    defs: dict[str, Any] = {}
    schema = _schema(cls, defs)
    out: dict[str, Any] = {"$schema": "https://json-schema.org/draft/2020-12/schema"}
    if title:
        out["title"] = title
    elif isinstance(cls, type):
        out["title"] = cls.__name__
    out.update(schema)
    if defs:
        out["$defs"] = defs
    return out


def _schema(tp: Any, defs: dict[str, Any]) -> dict[str, Any]:
    origin = get_origin(tp)
    if tp is str:
        return {"type": "string"}
    if tp is int:
        return {"type": "integer"}
    if tp is float:
        return {"type": "number"}
    if tp is bool:
        return {"type": "boolean"}
    if tp is type(None):
        return {"type": "null"}
    if tp is Any:
        return {}
    if origin is Literal:
        return {"enum": list(get_args(tp))}
    if origin in (list, tuple):
        inner = get_args(tp)[0] if get_args(tp) else Any
        return {"type": "array", "items": _schema(inner, defs)}
    if origin in (dict, Mapping):
        val_t = get_args(tp)[1] if len(get_args(tp)) > 1 else Any
        return {"type": "object", "additionalProperties": _schema(val_t, defs)}
    if origin in (Union, UnionType) or isinstance(tp, UnionType):
        args = get_args(tp)
        return {"anyOf": [_schema(a, defs) for a in args]}
    if dataclasses.is_dataclass(tp) and isinstance(tp, type):
        name = tp.__name__
        if name not in defs:
            defs[name] = {"title": name}  # placeholder against recursion
            hints = get_type_hints(tp)
            props = {}
            required = []
            for field in dataclasses.fields(tp):
                ftype = hints.get(field.name, field.type)
                props[field.name] = _schema(ftype, defs)
                if (
                    field.default is dataclasses.MISSING
                    and field.default_factory is dataclasses.MISSING  # type: ignore[misc]
                    and not _is_optional(ftype)
                ):
                    required.append(field.name)
            defs[name] = {
                "title": name,
                "type": "object",
                "properties": props,
                "required": required,
                "additionalProperties": False,
            }
        return {"$ref": f"#/$defs/{name}"}
    return {}
