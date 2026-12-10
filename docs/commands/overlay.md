# overlay

```text
omnitax overlay import JSON_FILE -o OVERLAY_DB [--db FILE] [-t NAME]
omnitax overlay export OVERLAY [-o FILE]
omnitax overlay check OVERLAY --db FILE [-t NAME]
omnitax overlay materialize OVERLAY --db FILE [-t NAME] -o FILE [--no-fuzzy] [-q] [--log-level LEVEL]
```

Manages overlay SQLite files (see [Adding your own taxa](../guides/overlays.md)). An overlay SQLite file holds only your added, changed or removed nodes, links and uninformative ids — never the base taxonomy — and can be mounted live on `--db` query commands (`--overlay FILE`, `--to-overlay FILE` on `translate`) or on [`omnitax serve`](serve.md) (`--overlay TAXONOMY=FILE`).

## Subcommands

- **`import`**: read a UTF-8 JSON overlay file and write an overlay SQLite file (`-o OVERLAY_DB`) atomically, building its word and trigram search indexes. With `--db FILE` (and `-t NAME` when the file holds more than one taxonomy), the overlay is checked against that base taxonomy before anything is written.
- **`export`**: export **only the overlay** from an overlay SQLite file (or JSON file) as UTF-8 JSON to `-o FILE` (atomically) or standard output. Refuses a base taxonomy database.
- **`check`**: validate an overlay SQLite or JSON file against `--db FILE` (`-t NAME`) without writing anything. Exit status 0 when valid, 1 when invalid (listing up to 20 problems).
- **`materialize`**: apply an overlay SQLite or JSON file onto `--db FILE` (`-t NAME`) and write a single flat taxonomy SQLite file to `-o FILE`, replacing `-o FILE` atomically so a running reader or server follows the new file on its next request. `--db` is untouched unless `-o` points to the same path. If `-o` does not exist yet and `--db` holds other taxonomies besides `-t`, they are copied into `-o`; if `-o` already exists, its other taxonomies are preserved and only the targeted taxonomy is replaced. `--no-fuzzy` skips the trigram index.

```bash
omnitax overlay import collection.json -o collection.sqlite --db taxonomies.sqlite -t ncbi
omnitax overlay check collection.sqlite --db taxonomies.sqlite -t ncbi
omnitax overlay export collection.sqlite -o collection.json
omnitax overlay materialize collection.sqlite --db taxonomies.sqlite -t ncbi -o served.sqlite
```
