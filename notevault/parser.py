"""Extract note metadata from a small, line-oriented Markdown subset."""

import re


def unquote(value):
    value = value.strip()
    if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0]:
        return value[1:-1].strip()
    return value


def parse_frontmatter(text):
    """Return the recognized fields and the remaining Markdown, unmodified."""
    block = re.match(r"\A---[ \t]*\r?\n(.*?)^---[ \t]*(?:\r?\n|\Z)", text, re.M | re.S)
    if not block:
        return {}, text

    fields = {}
    tags = set()
    in_tags = False
    for line in block[1].splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if in_tags and line.startswith("- "):
            items = [line[2:]]
        else:
            key, separator, value = line.partition(":")
            key = key.strip().casefold()
            value = value.strip()
            in_tags = key == "tags" and bool(separator) and not value
            if key in ("title", "date") and value:
                fields[key] = unquote(value)
            if key != "tags" or not separator:
                continue
            items = value.removeprefix("[").removesuffix("]").split(",")
        for item in items:
            tag = unquote(item).removeprefix("#").casefold()
            if tag:
                tags.add(tag)
    if tags:
        fields["tags"] = sorted(tags)
    return fields, text[block.end():]
