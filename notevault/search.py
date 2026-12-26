"""Boolean note search with field filters and frequency-based ranking."""

import re
import shlex

TITLE_WEIGHT = 4
CONTEXT = 120


def parse_query(query):
    """Split into OR groups, each containing implicitly ANDed predicates."""
    lexer = shlex.shlex(query, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ""
    lexer.quotes = '"'
    groups = [[]]
    expecting_term = True
    for token in lexer:
        operator = token.upper()
        if operator in ("AND", "OR"):
            if expecting_term:
                raise ValueError(f"expected a term before {operator}")
            if operator == "OR":
                groups.append([])
            expecting_term = True
            continue

        field, separator, value = token.partition(":")
        field = field.casefold()
        if not separator or field not in ("title", "tag"):
            field, value = "text", token
        elif field == "tag":
            value = value.removeprefix("#")
        if not value.strip():
            raise ValueError(f"empty {field} term")
        value = value.strip()
        groups[-1].append((field, value.lower() if field == "text" else value.casefold()))
        expecting_term = False
    if expecting_term:
        raise ValueError("expected a search term")
    return groups


def term_pattern(value):
    words = r"\s+".join(re.escape(word) for word in value.split())
    return re.compile(r"(?<!\w)" + words + r"(?!\w)", re.I)


def snippet(body, matches):
    first = min(matches, default=None)
    if not first:
        preview = body[:2 * CONTEXT]
        return " ".join(preview.split()) + ("…" if len(preview) < len(body) else "")

    left, right = first
    start = max(0, left - CONTEXT)
    end = right + CONTEXT
    before = body[start:left]
    after = body[right:end]
    if "\n\n" in before:
        before = before.rsplit("\n\n", 1)[1]
    elif start:
        before = "…" + re.sub(r"^\S*\s+", "", before)
    if "\n\n" in after:
        after = after.split("\n\n", 1)[0]
    elif end < len(body):
        after = re.sub(r"\s+\S*$", "", after) + "…"
    return " ".join((before + body[left:right] + after).split())


def search(notes, query):
    groups = parse_query(query)
    terms = {term for group in groups for term in group}
    patterns = {value: term_pattern(value) for field, value in terms if field == "text"}
    results = []
    for path, note in notes.items():
        scores = {}
        spans = {}
        for term in terms:
            field, value = term
            if field == "tag":
                if value in note["tags"]:
                    scores[term] = 0
            elif field == "title":
                if value in note["title"].casefold():
                    scores[term] = 0
            else:
                pattern = patterns[value]
                score = TITLE_WEIGHT * len(pattern.findall(note["title"]))
                occurrences = pattern.finditer(note["body"])
                if first := next(occurrences, None):
                    spans[term] = first.span()
                    score += 1 + sum(1 for match in occurrences)
                if score:
                    scores[term] = score

        matched = set()
        for group in groups:
            if all(term in scores for term in group):
                matched.update(group)
        if matched:
            results.append({
                "path": path,
                "title": note["title"],
                "tags": note["tags"],
                "score": sum(scores[term] for term in matched),
                "snippet": snippet(note["body"], (spans[term] for term in matched if term in spans)),
            })
    return sorted(results, key=lambda row: (-row["score"], row["path"]))
