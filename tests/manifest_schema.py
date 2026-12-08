"""manifest_schema.py -- a standard-library JSON Schema validator for KiCad's manifest schemas

Checks a document against the draft-07 subset KiCad's api.v1.schema.json (plugin.json) and
pcm.v2.schema.json (metadata.json) use, so tests/test_c_package.py needs no package. A schema
keyword it does not check raises ValueError, so a later KiCad schema cannot pass unchecked.

Usage:
  from tests.manifest_schema import validate
  validate(document, schema)      # raises ValueError("<path>: what is wrong") on the first problem

Outputs:
  None; returns None when the document is valid.

Library: imported by tests/test_c_package.py (not a test file: tests/run.sh collects test_*.py only)
"""
import re

KNOWN = {"$schema", "$id", "title", "description", "default", "$ref", "definitions", "type",
         "properties", "required", "additionalProperties", "patternProperties", "items", "enum",
         "pattern", "maxLength", "minItems", "minimum", "uniqueItems"}
TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": (int, float)}


def validate(doc, schema, root=None, path="$"):
    root = root or schema
    unknown = set(schema) - KNOWN
    if unknown:                                   # never pass silently on a keyword we don't check
        raise ValueError(f"{path}: schema keyword(s) not supported: {sorted(unknown)}")
    if schema.get("additionalProperties") not in (None, True, False):
        raise ValueError(f"{path}: additionalProperties other than true or false is not supported")
    if "$ref" in schema:
        node = root
        for part in schema["$ref"].removeprefix("#/").split("/"):
            node = node[part]
        return validate(doc, node, root, path)
    t = schema.get("type")
    if t and (not isinstance(doc, TYPES[t]) or (t in ("integer", "number") and isinstance(doc, bool))):
        raise ValueError(f"{path}: expected {t}, got {type(doc).__name__}")
    if "enum" in schema and doc not in schema["enum"]:
        raise ValueError(f"{path}: {doc!r} not one of {schema['enum']}")
    if isinstance(doc, str):
        if "pattern" in schema and not re.search(schema["pattern"], doc):
            raise ValueError(f"{path}: {doc!r} doesn't match {schema['pattern']}")
        if len(doc) > schema.get("maxLength", len(doc)):
            raise ValueError(f"{path}: longer than {schema['maxLength']}")
    if isinstance(doc, (int, float)) and "minimum" in schema and doc < schema["minimum"]:
        raise ValueError(f"{path}: {doc} below {schema['minimum']}")
    if isinstance(doc, list):
        if len(doc) < schema.get("minItems", 0):
            raise ValueError(f"{path}: fewer than {schema['minItems']} items")
        if schema.get("uniqueItems") and len({repr(x) for x in doc}) != len(doc):
            raise ValueError(f"{path}: items not unique")
        for i, item in enumerate(doc):
            if "items" in schema:
                validate(item, schema["items"], root, f"{path}[{i}]")
    if isinstance(doc, dict):
        for key in schema.get("required", []):
            if key not in doc:
                raise ValueError(f"{path}: missing required {key!r}")
        props, pats = schema.get("properties", {}), schema.get("patternProperties", {})
        for key, value in doc.items():
            matched = [s for p, s in pats.items() if re.search(p, key)]
            if key in props:
                validate(value, props[key], root, f"{path}.{key}")
            for s in matched:
                validate(value, s, root, f"{path}.{key}")
            if key not in props and not matched and schema.get("additionalProperties") is False:
                raise ValueError(f"{path}: unexpected property {key!r}")
