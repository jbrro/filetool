"""Extract note metadata from a small, line-oriented Markdown subset."""

import re
from datetime import date
from pathlib import PurePosixPath


HEADING = re.compile(r"^ {0,3}(#{1,6})[ \t]+(.+?)\s*$")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
WORD = re.compile(r"\w+(?:['’-]\w+)*")
WIKILINK = re.compile(r"(?<!\\)\[\[([^\[\]]+)\]\]")
TAG = re.compile(r"(?<![\w/#\\])#(\w+(?:[-/]\w+)*)")
TASK = re.compile(r"^\s*(?:[-*+]\s+)?(?:\[([ xX])\]\s+|TODO\b\s*:?\s*)(.+)$")
DUE = re.compile(r"(?:\bdue(?:\s*[:=(]\s*|\s+)|📅\s*)(\d{4}-\d{2}-\d{2})\b", re.I)


def due_date(text):
    match = DUE.search(re.sub(r"`[^`]*`", "", text))
    if match:
        try:
            return date.fromisoformat(match[1]).isoformat()
        except ValueError:
            return None
    return None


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


def prose_lines(body, first_line):
    fence = ""
    for number, line in enumerate(body.splitlines(), first_line):
        marker = FENCE.match(line)
        if fence:
            if marker and marker[1].startswith(fence) and not marker[2].strip():
                fence = ""
        elif marker:
            fence = marker[1]
        else:
            yield number, line


def parse_note(text, path):
    fields, body = parse_frontmatter(text)
    first_line = 1 + text.count("\n", 0, len(text) - len(body))
    body = body.replace("\r\n", "\n")
    headings = []
    tags = set(fields.get("tags", []))
    links = {}
    todos = []
    for number, line in prose_lines(body, first_line):
        if heading := HEADING.match(line):
            label = re.sub(r"\s+#+$", "", heading[2]).strip()
            headings.append({"level": len(heading[1]), "text": label, "line": number})
        prose = re.sub(r"`[^`]*`|\]\([^)]*\)", " ", line)
        for link in WIKILINK.findall(prose):
            target = link.partition("|")[0].partition("#")[0].strip()
            if target:
                links[target] = None
        tags.update(tag.casefold() for tag in TAG.findall(WIKILINK.sub(" ", prose)))
        if task := TASK.match(line):
            todos.append({"line": number, "text": task[2].strip(),
                          "done": task[1] in ("x", "X"), "due": due_date(task[2])})

    fallback = next((item["text"] for item in headings if item["level"] == 1), None)
    return {
        "title": fields.get("title") or fallback or PurePosixPath(path).stem,
        "date": fields.get("date"),
        "headings": headings,
        "tags": sorted(tags),
        "links": list(links),
        "todos": todos,
        "body": body,
        "words": len(WORD.findall(body)),
    }
