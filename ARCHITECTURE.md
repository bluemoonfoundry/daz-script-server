# DazScript Server — Architecture

## Overview

DazScript Server is a DAZ Studio pane plugin (`.dll` / `.dylib`) that embeds
an HTTP server inside the DAZ Studio process. External clients send DazScript
code over HTTP; the plugin executes it on DAZ Studio's main Qt thread and
returns a JSON response.

---

## Component Map

```mermaid
graph TD
    Client["External Client<br/>(Python / JS / PS1)"]

    subgraph Plugin["DazScript Server Plugin"]
        SLT["ServerListenThread<br/>(httplib, std::thread)"]
        Pane["DzScriptServerPane<br/>(Qt main thread)"]

        subgraph Services["Services"]
            Auth["AuthenticationService"]
            Rate["RateLimiterService"]
            WL["IPWhitelistService"]
            Met["MetricsCollector"]
        end

        subgraph Exec["Execution"]
            RV["RequestValidator"]
            RP["RequestProcessor"]
            ARM["AsyncRequestManager"]
        end

        subgraph Infra["Infrastructure"]
            SR["SecureRandom"]
            JB["JsonBuilder"]
            SS["ServerSettings / ServerConfig"]
        end
    end

    DAZ["DAZ Studio<br/>(DzScript engine, scene graph)"]

    Client -->|HTTP POST /execute| SLT
    SLT -->|sync + DS4 async submit:<br/>MainThreadCall (queued, bounded)| Pane
    SLT -->|DS6 async: validate + enqueue| ARM
    Pane --> Auth
    Pane --> Rate
    Pane --> WL
    Pane --> Met
    Pane --> RV
    RV --> RP
    RP -->|Main thread| DAZ
    RP --> ARM
    ARM -->|QueuedConnection| Pane
    Auth --> SR
    JB -.-> Pane
    SS -.-> Services
    SS -.-> Exec
```

---

## Threading Model

```mermaid
sequenceDiagram
    participant C as Client
    participant H as HTTP thread (std::thread)
    participant M as Main Qt thread
    participant D as DzScript engine

    C->>H: POST /execute (JSON body)
    Note over H: Parse body, validate auth header
    H->>M: post MainThreadCall (QueuedConnection, bounded wait)
    Note over M: handleExecuteRequest()
    M->>M: Check concurrent limit
    M->>M: Check IP whitelist
    M->>M: Check rate limit
    M->>M: Validate body & token
    M->>D: DzScript::execute()
    D-->>M: result / error
    M-->>H: response struct
    H-->>C: HTTP 200 JSON
```

**Rules that must never be broken:**

1. `DzScript`, `QScriptEngine`, and all DAZ API calls on the **main thread only**.
2. Every HTTP-worker crossing to the main thread (execute, register, render
   submit, save-copy, capabilities, Studio 4 async submit, companion-plugin
   routes) goes through `callOnMainThread()` in `RequestHandlers.cpp`: a
   bounded, cancellable queued call (`MainThreadCall`), never a bare
   `Qt::BlockingQueuedConnection` (which cannot time out and leaves the result
   unset if the invoke fails). It answers 503 `STUDIO_BUSY` when Studio is busy
   or the call isn't started within the request timeout, and 500
   `INTERNAL_ERROR` if the call can't be posted, throws, or returns an invalid
   status. On Studio 6, async script submission uses only local, reentrant Qt
   Core values and mutex-protected services so it can enqueue while the main
   thread is busy. Studio 4 keeps the main-thread crossing for submission
   because its JSON parser uses `QScriptEngine`.
3. `DzScript` objects must be created **and** destroyed on the main thread.
4. `killRender()` must be invoked via a signal on the main thread, not from
   the HTTP thread.
5. HTTP workers must not read GUI-owned mutable settings; async handlers receive
   immutable snapshots captured before the server starts.
6. Structured job reports follow the same split as rule 2: on Studio 6, polling
   workers may ingest JSONL for live observation; on Studio 4, the final report
   is parsed in `markCompleted()` on the main thread after the script returns.
7. No worker path may touch GUI objects, `DzScript`, the DAZ API, or shared
   mutable state that is not mutex-protected.

---

## Async Request Lifecycle

```mermaid
stateDiagram-v2
    [*] --> queued : POST /execute/async
    queued --> running : dispatcher picks up request
    queued --> cancelled : DELETE /requests/{id}
    running --> completed : script returns
    running --> failed : script throws
    running --> cancel_requested : DELETE /requests/{id}
    cancel_requested --> cancelled : render aborted by killRender()
    cancel_requested --> completed_after_cancel_request : script returns anyway
    cancel_requested --> failed : script throws
    running --> stale : stuck-job timeout
    cancel_requested --> stale : stuck-job timeout
    stale --> completed_after_stale : script returns late
    stale --> failed : script throws late
    stale --> cancelled : render aborted late
    completed --> [*] : TTL 1h cleanup
    failed --> [*] : TTL 1h cleanup
    cancelled --> [*] : TTL 1h cleanup
    completed_after_cancel_request --> [*] : TTL 1h cleanup
    completed_after_stale --> [*] : TTL 1h cleanup
```

A running script can't be interrupted, so `DELETE` only *requests* a stop
(`cancel_requested`); the status then reports what really happened once the
script returns. `stale` is not final either: the server stops waiting on a job
after the stuck-job timeout (default 30 min), but if the script finishes later
its real outcome replaces `stale` (the `completed_after_*` states). Long-pollers
get the `success:false` / `JOB_STALE` answer instead of hanging. The terminal
states are `completed`, `failed`, `cancelled`, `completed_after_cancel_request`
and `completed_after_stale`. The source of truth is the `RequestStatus` enum
in `include/AsyncRequestManager.h`.

`AsyncRequestManager` owns the queue and the map of in-flight requests.
A cleanup timer fires every 5 minutes and purges entries older than 1 hour.

---

## Request Processing Pipeline

```mermaid
flowchart TD
    A[HTTP handler receives request] --> B{Concurrent limit?}
    B -->|exceeded| R429a[HTTP 429]
    B -->|ok| C{IP whitelisted?}
    C -->|blocked| R403[HTTP 403]
    C -->|ok| D{Rate limited?}
    D -->|exceeded| R429b[HTTP 429]
    D -->|ok| E{Body size OK?}
    E -->|too large| R413[HTTP 413]
    E -->|ok| F{Token valid?}
    F -->|invalid| R401[HTTP 401]
    F -->|ok| G{Input valid?}
    G -->|invalid| R400[HTTP 400]
    G -->|ok| H[Wrap in IIFE, inject args]
    H --> I[Capture print output]
    I --> J[DzScript::execute]
    J --> K[Update metrics, write log]
    K --> L[HTTP 200 JSON response]
```

---

## Service Responsibilities

### AuthenticationService

- Generates 128-bit tokens via `SecureRandom` (CryptoAPI on Windows,
  `/dev/urandom` on Unix/macOS)
- Stores token to `~/.daz3d/dazscriptserver_token.txt` with `chmod 600`
- Validates `X-API-Token` and `Authorization: Bearer` headers
- Thread-safe: token loaded once at startup, read-only thereafter

### RateLimiterService

- Per-IP sliding-window counter (default: 60 req / 60 s)
- `QMutex`-protected map; stale entries cleaned up every 100 requests

### IPWhitelistService

- Exact-match list, comma-separated in settings
- `QMutex`-protected; applied after concurrent limit, before rate limit

### MetricsCollector

- Monotonic counters for total, successful, and failed requests, plus auth
  failures
- Persisted via QSettings across DAZ Studio restarts
- Provides uptime (seconds since server start) and calculated success rate

### AsyncRequestManager

- Thread-safe queue (`QMutex`) for incoming async work items
- Map of `request_id → AsyncRequest` for status and result retrieval
- TTL cleanup timer (Qt timer, fires on main thread)
- Long-poll support: `GET /requests/{id}/result?wait=true` holds the HTTP
  worker in a sleep-poll loop (`ASYNC_RESULT_POLL_INTERVAL_MS`, 500 ms; no
  `QWaitCondition`) until the request is terminal or `stale`, the timeout
  fires, or the client disconnects

---

## Data Flow: Script Arguments

```
Client JSON body
  └─ "args": { "key": "value" }
       │
       ▼
  QScriptEngine::evaluate("var __args = JSON.parse('" + escaped_args + "');")
       │
       ▼
  Script wrapping:
    (function(){
      // user script
    }).call(null, __args)
       │
       ▼
  Inside DazScript: getArguments()[0]  →  { key: "value" }
```

---

## Settings Storage

| Platform | Location |
|----------|----------|
| Windows  | `HKEY_CURRENT_USER\Software\DAZ 3D\DazScriptServer` |
| macOS    | `~/Library/Preferences/com.daz3d.DazScriptServer.plist` |
| Linux    | `~/.config/DAZ 3D/DazScriptServer.conf` |

Settings are a plain `ServerSettings` struct; `SettingsService` reads and
writes it through `QSettings`, validating and clamping each value against
the ranges in `include/ServerConfig.h` (the same ranges the settings pane
spin boxes use).

---

## Build System

```
CMakeLists.txt          — top-level: sets plugin type, platform flags
src/CMakeLists.txt      — source list, DAZ SDK include/link, MSVC /MD flag
include/common_version.h — DZSRV_VERSION_STR, bumped per release
```

Platform-specific notes:

- **Windows MSVC**: `/MD /U_DEBUG` — force multi-threaded DLL CRT, suppress
  DAZ SDK debug macros that conflict with Release builds
- **Windows link**: `ws2_32` (Winsock), `advapi32` (CryptoAPI)
- **macOS/Linux**: `SecureRandom` uses `/dev/urandom`; `chmod 600` via POSIX
  `chmod(2)`

---

## Key Design Decisions

### Why cpp-httplib instead of a Qt HTTP server?

Qt 4.8 (the SDK's Qt) has `QHttp` but it is deprecated and removed in later
Qt versions. `cpp-httplib` is header-only, zero-dependency, and well-maintained.
It runs on a dedicated thread managed by `ServerListenThread`.

### Why different crossings for synchronous and asynchronous execution?

The DAZ Studio SDK explicitly requires all scene-graph and script-engine
operations on the main thread. Synchronous `/execute` and
`/scripts/{id}/execute` therefore post a `MainThreadCall` with
`Qt::QueuedConnection` and wait for the result. A request that is still
queued when its client disconnects, or when the server timeout passes, gives
up with 503 `STUDIO_BUSY` and is never run; a script that has started is
always waited for. With a plain `BlockingQueuedConnection`, one stuck script
made every queued request hold its concurrency slot forever, until all
requests got 429 (daz-script-server-3w3y). On Studio 6, async script
endpoints validate request value data on the HTTP worker and submit directly to
the mutex-protected `AsyncRequestManager`; blocking on the main thread here
would prevent submission and queued cancellation while a prior script is
running. Studio 4 keeps submission on the main thread because its JSON fallback
uses `QScriptEngine`. In both builds the manager posts execution to the main
thread, where `DzScript` is loaded and run.

### Why session-only script registry?

Persistent script storage would require a file-system schema and migration
logic. Session-only storage keeps the registry simple: clients re-register on
HTTP 404 (which happens after a DAZ Studio restart). The tradeoff is that
clients need a small registration step at startup.
