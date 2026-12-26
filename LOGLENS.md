# loglens

`loglens` is a Python standard-library-only CLI for analyzing application and
web-server logs. It accepts files or stdin and tolerates malformed non-empty
lines without stopping the report.

## Quick start

Analyze ISO timestamp + level + message lines from stdin:

```sh
printf '%s\n' \
  '2026-12-26T10:00:00Z INFO service started' \
  '2026-12-26T10:01:00Z ERROR user id=abc123 failed' \
  | python3 -m loglens
```

Analyze a file, keeping only records in an inclusive time window:

```sh
printf '%s\n' \
  '2026-12-26T10:00:00Z INFO service started' \
  '2026-12-26T10:01:00Z ERROR user id=abc123 failed' \
  > loglens-example.log
python3 -m loglens loglens-example.log --since 2026-12-26T10:01:00Z
rm loglens-example.log
```

Use `-` explicitly for stdin when combining file arguments and a pipe:

```sh
printf '%s\n' '2026-12-26T10:02:00Z INFO piped record' | python3 -m loglens -
```

## Input formats

`--format auto` is the default. Use an explicit format when a source is known:

- `text`: `2026-12-26T10:00:00Z ERROR connection failed`
- `access`: common Apache/Nginx lines such as
  `127.0.0.1 - - [26/Dec/2026:10:00:00 +0000] "GET / HTTP/1.1" 200 123`
- `json`: one JSON object per line, using common keys such as `timestamp`,
  `level`, `message`, `status`, and `duration_ms`

```sh
printf '%s\n' \
  '{"timestamp":"2026-12-26T10:00:00Z","level":"INFO","message":"ready"}' \
  | python3 -m loglens --format json --json
```

Apache/Nginx `rt=0.125` and `request_time=0.125` values are treated as seconds
and reported as 125 milliseconds. JSON duration keys ending in `_ms` are
milliseconds; `request_time` is seconds.

```sh
printf '%s\n' \
  '127.0.0.1 - - [26/Dec/2026:10:00:00 +0000] "GET /health HTTP/1.1" 200 18 "-" "curl" rt=0.012' \
  | python3 -m loglens --format access
```

## Options

```text
--format {auto,text,json,access}  Input format (default: auto)
--top N                          Number of normalized top error messages
--since ISO                      Inclusive lower timestamp bound
--until ISO                      Inclusive upper timestamp bound
--level LEVEL                    Include a level; repeat or use commas
--json                           Emit JSON instead of the text report
--fail-on-error-rate RATE        Exit 1 when rate is at least RATE (0 to 1)
```

Examples:

```sh
printf '%s\n' \
  '2026-12-26T10:00:00Z INFO ready' \
  '2026-12-26T10:01:00Z ERROR failed id=1' \
  '2026-12-26T10:02:00Z ERROR failed id=2' \
  | python3 -m loglens --level ERROR --top 1 --json
```

The error rate counts error-like levels (`ERROR`, `CRITICAL`, `FATAL`, and
similar) plus HTTP status codes 400 and above, divided by parsed records.
`--fail-on-error-rate` is useful in scripts:

```sh
printf '%s\n' '2026-12-26T10:00:00Z ERROR failed' \
  | python3 -m loglens --fail-on-error-rate 0.5
```

That command prints the report and exits with status `1`. Invalid arguments or
unreadable files exit with status `2`.

## Report contents

The report includes:

- total, parsed, malformed, and empty line counts
- counts by normalized level and UTC hour for timezone-aware timestamps
- normalized top error messages, with numbers and IDs replaced by placeholders
- HTTP status-code distribution
- response-time p50, p90, and p99 using linear interpolation
- error count and error rate

Malformed non-empty lines are counted and skipped. Blank lines are counted
separately and do not count as malformed. When a time filter is used, records
without timestamps cannot satisfy it and are excluded from the filtered
statistics.

