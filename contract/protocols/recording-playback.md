# Recording playback

| | |
|---|---|
| **ID** | recording-playback |
| **Purpose** | Find, replay, seek and export finalized recordings, and govern their retention and archive. |
| **Status** | E5 |
| **Seams** | C1 |
| **Schemas** | `recording-frames.schema.json`, `error.schema.json` |

## Steps

| n | edge | from → to | transport | message | role | effect | refusal | told |
|---|---|---|---|---|---|---|---|---|
| 1 | SF-CO | SF → CO | HTTP | list or read | request | Core MUST check current policy and expose only visible finalized recordings [C1/recording-list-not-visible]. | 404 when invisible | caller |
| 2 | SF-CO | CO → SF | HTTP | list or record | response | Core MUST return only visible finalized recordings [C1/recording-list-not-visible]. | — | caller |
| 3 | SF-CO | SF → CO | HTTP | frames request | request | Core MUST check current policy [C1/recording-list-not-visible]. | 404 when invisible; 422 malformed range | caller |
| 4 | SF-CO | CO → SF | HTTP | frames and end | response | Core MUST withhold input unless requested and authorized, terminate the stream, and audit once when input or login was served [C1/recording-frames-input-withheld; C1/recording-frames-input-served]. | — | caller |
| 5 | SF-CO | SF → CO | HTTP | seek request | request | Core MUST check policy and seek bounds [C1/recording-list-not-visible; C1/recording-seek-limit-429]. | 404, 409, 422, 429 or 503 | caller |
| 6 | SF-CO | CO → SF | HTTP | seek result | response | Core MUST return the prefix at the named index [owed]. | — | caller |
| 7 | SF-CO | SF → CO | HTTP | export request | request | Core MUST check matching export permission [C1/recording-export-403; C1/recording-export-404; C1/recording-export-limit-429]. | 403, 404 or 429 | caller |
| 8 | SF-CO | CO → SF | HTTP | tar archive | response | Core MUST terminate the export tar archive [C1/recording-export]. | — | caller |
| 9 | SF-CO | CO → SF | event stream | retention and disk alerts | notification | Core MUST maintain retention-off and low-disk alerts [C1/alerts-retention-off]. | — | surface |

A time maps to a frame index by scanning output frames in file order for the first whose output stamp is at or after the requested time. If that is the first output frame, the index is 0, including any preceding login head and size marker. If it is a later output frame, the index is that frame's index. If none qualifies, the index is the end of the effective walk and the answer says the range is empty. No minimum or maximum timestamp is substituted for file order.

## Access and reads

Every request checks current policy. The owner may watch the recording; a `session.join.ro` or `session.join.rw` holder may watch when its target filter matches. An absent inventory target matches only `*`, `id:` and `host:` by id. A record identifies its target only by id. An unknown, invisible, deleted or indeterminate recording answers 404 `recording_not_found`. Listing returns only visible finalized recordings, with accounting state; paging uses an opaque cursor and a limit of 1–500.

`recording.input` adds recorded input and login frames to what its holder may already watch; owners have no exception. Codes 1, 6, 7 and 8 are withheld unless the request asks for them and the caller holds that permission. Every withheld frame leaves its index unused and the answer reports withholding. Codes 0, 2, 3, 4, 5, 9 and 10 are available to watchers. A code-2 gap retains its code and line; it is never spliced away.

Frame indices are positions in the effective chain walk, excluding quarantined unconfirmed suffixes. A range past the walk end is clipped to its end, and is empty when `from_index` is at or past the end; a seek past the end names the end. A malformed range (`from_index` greater than `to_index` or either outside u64) answers 422. A half-open range `[from_index, to_index)` contains every frame in file order in that interval, of any code, subject to withholding. The response uses `recording-frames.schema.json` and ends in its mandatory end record. A missing terminator makes the response fail. A seek returns the screen as of the end of the frame before its named index; that index is the first frame not yet applied and the point where reading continues. A recording without a size marker before its first terminal frame has no proven initial size, even if a later marker exists; seek refuses it, while range replay remains available. A seek rebuilds from the start on a separate seek-only VT worker. Each seek MUST open its own grid under a fresh path-safe id of `seek-` followed by 32 lowercase hexadecimal digits, never the recording session id, and MUST close it when the seek ends [owed]. The initial code-10 marker supplies `open` size; each later marker produces a `resize` at its place in frame order [owed]. On connecting to the seek VT instance, the core MUST close every grid listed in `hello_ack.grids`, since none can belong to a running seek [owed]. There are no stored grid snapshots for seeks in v1.

## Export and retention

`recording.export` is a distinct permission evaluated with the caller's target filters. It requires neither watch nor `recording.input`, and its bundle includes recorded input. Only finalized recordings may be exported. A caller who cannot watch and lacks matching export permission receives 404 `recording_not_found`; a watcher without matching export permission receives 403 `forbidden`. The uncompressed POSIX tar contains each whole linked pair, including unconfirmed suffixes, under its manifest-relative member name, plus `manifest.json`, `audit.jsonl`, and `projection.json`. `audit.jsonl` contains one projected JSON line per session audit line in file order. `projection.json` has the published `recording-projection.schema.json` shape `[{line, field, member}]`; `member` is null when the field was removed. Each path-valued audit field is replaced by its bundle member name or removed if the bundle has no such member; all other fields are retained. No host path crosses the wire. The stored audit remains unchanged. `recording.exported` is appended and synced before the first byte. An export lacking tar end-of-archive blocks is failed.

A list may be filtered by target, owner, session type and time. A record is closed and carries no path. The core appends `recording.replayed` once for each frames request that served at least one input or login frame. `session.sftp` is named by the corpus for the files stage; it is not added to this release's policy enum.
