"""Tiny JSON Schema subset validator (stdlib only).

Supports: $ref (local), type, enum, pattern, patternProperties (as allowed extras),
required, properties, additionalProperties:false, items, minItems, minimum,
minLength, maxLength, format:date-time. Enough for schema/sticker-data.schema.json;
the file is plain draft 2020-12, so full validators (e.g. `jsonschema`) accept it too.
"""
import re
from datetime import datetime

_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool}


def parse_ts(value):
    """Parse RFC 3339 date-time with explicit offset; return aware datetime or None."""
    if not isinstance(value, str) or not re.search(r"(Z|[+-]\d\d:\d\d)$", value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def _is_type(v, t):
    if t == "integer":
        return isinstance(v, int) and not isinstance(v, bool)
    if t == "number":
        return isinstance(v, (int, float)) and not isinstance(v, bool)
    return isinstance(v, _TYPES[t]) and not (t != "boolean" and isinstance(v, bool))


def check(instance, schema, root, path="$", strict=True):
    """Return list of (path, message). strict=False tolerates unknown properties."""
    errs = []
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].lstrip("#/").split("/"):
            node = node[part]
        return check(instance, node, root, path, strict)
    if "type" in schema and not _is_type(instance, schema["type"]):
        return [(path, f"expected {schema['type']}, got {type(instance).__name__}")]
    if "enum" in schema and instance not in schema["enum"]:
        errs.append((path, f"{instance!r} not one of {schema['enum']}"))
    if isinstance(instance, str):
        if "pattern" in schema and not re.search(schema["pattern"], instance):
            errs.append((path, f"{instance!r} does not match {schema['pattern']}"))
        if len(instance) < schema.get("minLength", 0):
            errs.append((path, "string too short"))
        if len(instance) > schema.get("maxLength", 10**9):
            errs.append((path, "string too long"))
        if schema.get("format") == "date-time" and parse_ts(instance) is None:
            errs.append((path, f"{instance!r} is not an RFC 3339 date-time with offset"))
    if _is_type(instance, "number") and not isinstance(instance, bool) and "minimum" in schema:
        if instance < schema["minimum"]:
            errs.append((path, f"{instance} below minimum {schema['minimum']}"))
    if isinstance(instance, list):
        if len(instance) < schema.get("minItems", 0):
            errs.append((path, f"needs at least {schema['minItems']} item(s)"))
        if "items" in schema:
            for i, el in enumerate(instance):
                errs += check(el, schema["items"], root, f"{path}[{i}]", strict)
    if isinstance(instance, dict):
        props = schema.get("properties", {})
        for r in schema.get("required", []):
            if r not in instance:
                errs.append((path, f"missing required property '{r}'"))
        extra_ok = [re.compile(p) for p in schema.get("patternProperties", {})]
        for k, v in instance.items():
            if k in props:
                errs += check(v, props[k], root, f"{path}.{k}", strict)
            elif strict and schema.get("additionalProperties") is False and not any(p.search(k) for p in extra_ok):
                errs.append((path, f"unknown property '{k}'"))
    return errs
