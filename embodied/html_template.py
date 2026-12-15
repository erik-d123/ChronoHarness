"""Put archived records into the data slot of a standalone HTML viewer."""
import json


def script_json(data):
    """Compact JSON that cannot close the script tag it is written into."""
    return json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")


def embed(template, placeholder, value):
    if placeholder not in template:
        raise ValueError(f"Template has no {placeholder!r} placeholder")
    return template.replace(placeholder, value)
