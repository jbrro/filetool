"""Resolve wiki references against indexed names, never against the filesystem."""

import posixpath
from collections import defaultdict
from pathlib import PurePosixPath


class LinkGraph:
    def __init__(self, notes):
        self.paths = defaultdict(set)
        self.names = defaultdict(set)
        for path, note in notes.items():
            filename = PurePosixPath(path)
            self.paths[str(filename.with_suffix("")).casefold()].add(path)
            self.names[filename.stem.casefold()].add(path)
            self.names[note["title"].casefold()].add(path)

        incoming = {path: set() for path in sorted(notes)}
        self.broken_links = []
        for source in incoming:
            for target in notes[source]["links"]:
                matches = self.candidates(target, source)
                if len(matches) == 1:
                    destination, = matches
                    incoming[destination].add(source)
                else:
                    reason = "ambiguous" if matches else "missing"
                    self.broken_links.append({"source": source, "target": target, "reason": reason})
        self.backlinks = {path: sorted(sources) for path, sources in incoming.items()}
        self.orphans = [path for path, sources in incoming.items() if not sources - {path}]

    def candidates(self, target, source=""):
        key = target.strip().casefold()
        name = key.removesuffix(".md")
        if "/" in key:
            if key.startswith(("./", "../")):
                name = posixpath.join(posixpath.dirname(source).casefold(), name)
            return self.paths.get(posixpath.normpath(name.lstrip("/")), set())
        if key.endswith(".md") and name in self.paths:
            return self.paths[name]
        return self.names.get(name, set())

    def backlinks_for(self, target=None):
        if target is None:
            return self.backlinks
        matches = self.candidates(target)
        if not matches:
            raise ValueError(f"unknown note: {target}")
        if len(matches) > 1:
            raise ValueError(f"ambiguous note: {target}; specify a path")
        path, = matches
        return {path: self.backlinks[path]}
