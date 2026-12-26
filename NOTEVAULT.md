# NoteVault

Index and search a local folder of Markdown notes with Python 3.10+ and the
standard library. Nothing to install. Run these examples from the directory
containing `notevault/` and `sample_notes/`. Replace `sample_notes` with your
notes directory to use your own vault.

## Build a snapshot

```sh
python3 -m notevault --help
python3 -m notevault index sample_notes
python3 -m notevault index sample_notes --json
```

The first run on the supplied folder adds seven notes. The next run reports
`notes: 7`, `skipped: 7` and zero added, updated or removed. **Run `index`
again after editing notes.** The other commands only read the saved snapshot.
Every command supports `--json`; errors go to stderr with a nonzero exit code.

- Scans regular UTF-8 `.md` files recursively, case-insensitive on the extension.
  Dotfiles, hidden directories and symlinks are skipped. Use a real directory
  as the root. Paths in results are relative to it.
- The versioned `.notevault.json` inside the root includes the note bodies in
  plain text. Keep it as private as the notes. No external service is involved.
- Matching nanosecond mtime, ctime and size skip reading the note. If any
  change, SHA-256 distinguishes content edits from timestamp-only changes.
  Identical content skips parsing. Deleted paths disappear from the snapshot.
- A changed snapshot replaces the old one only after a successful write.
  An unreadable note or invalid index stops the refresh. To rebuild from
  scratch, move the old index aside and rerun the first `index` command.

## Search

```sh
python3 -m notevault search sample_notes 'tide AND tag:field'
python3 -m notevault search sample_notes 'tag:birds title:marsh OR tag:coast "low tide"' --json
```

The first search ranks **Tide Table** (6), **Shorebirds** (2) and **Salt
Marsh** (1). The first snippet is:

> Low tide exposes the sandbar. Mark the tide line on the map for [[Pier Walk]].

The JSON search returns `Tides.md` and `field/Marsh.md`. Results include the
path, title, tags, score and a snippet around the first matching body term,
or a preview for title-only and filter-only matches.

- Search is case-insensitive. Bare terms match whole words in the body or
  title. Double quotes group a phrase; use outer shell quotes to preserve them.
- Spaces mean `AND`. `AND` binds more tightly than `OR`; each OR branch has
  its own filters. No parentheses or regular expressions are needed or parsed.
- `tag:` matches a complete tag with or without `#`. `title:` matches a
  substring. Filters can stand alone and do not add points.
- Each distinct text term in a successful branch scores one point per body
  occurrence plus four per title occurrence. An H1 used as the title still
  counts in the body. Ties sort by relative path.

## Follow links and check the vault

```sh
python3 -m notevault backlinks sample_notes 'Tide Table'
python3 -m notevault backlinks sample_notes --json
python3 -m notevault report sample_notes --as-of 2026-12-26
python3 -m notevault report sample_notes --as-of 2026-12-26 --json
```

`Walk.md` and `field/Shorebirds.md` link to `Tides.md`. Omitting the target
returns the entire reverse graph, including notes with no inbound links.
Links resolve case-insensitively by unique title or filename stem. Use a
vault-relative path with optional `.md` to disambiguate, or `./` and `../`
relative to the linking note. Section names and aliases in links such as
`[[Tide Table#North inlet|the inlet log]]` do not change the target note.

The sample report counts **7 notes, 192 words, 5 distinct tags, 4 open todos
and 1 overdue** on December 26, 2026. Tag counts measure notes per tag.
`Inbox.md` deliberately demonstrates both diagnostics: no other note links
to it (an orphan), and `[[Old Lighthouse]]` is missing. Ambiguous references
are also listed as broken rather than guessed. Self-links do not prevent
orphan status.

## Review open tasks

```sh
python3 -m notevault todos sample_notes --as-of 2026-12-26
python3 -m notevault todos sample_notes --as-of 2026-12-26 --overdue --json
```

The four open tasks sort by due date, undated last, then path and line.
Only `Tides.md:12` is overdue, due December 22. The task due December 26
is not yet overdue. Both `todos` and `report` default to the local calendar
date unless `--as-of YYYY-MM-DD` is supplied. No reindex is needed as time passes.

## Markdown conventions

- This is a small Markdown and YAML-like subset, not a full parser. Delimit
  optional frontmatter with `---` lines at the start. `title` and `date` are
  strings. `tags` accepts comma-separated values, a bracketed list or a block
  of dash-prefixed items. See `sample_notes/Tides.md` and `sample_notes/Harbor.md`.
- The first `#` heading supplies a missing title, otherwise the filename stem
  does. Headings from `#` through `######` retain their level and source line.
  Inline tags like `#field` and `#trip/day-1` merge with frontmatter tags.
- Start tasks with `TODO`, `TODO:`, or `- [ ]`. Checked `[x]` and `[X]` tasks
  are recorded but excluded from open counts. Use `due:YYYY-MM-DD`,
  `due YYYY-MM-DD`, `@due(YYYY-MM-DD)` or `📅 YYYY-MM-DD`. Invalid calendar
  dates count as undated. Lines are numbered from 1 including frontmatter.
- Fenced code does not create headings, links, tags or tasks. The full body,
  including code and Markdown labels but excluding frontmatter, remains
  searchable. Word counts use word tokens including internal hyphens and
  apostrophes, not rendered Markdown.
