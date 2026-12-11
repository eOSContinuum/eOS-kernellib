# Writing HTTP/1 applications

An HTTP/1 application on eOS-kernellib supplies a clonable server object at `/usr/WWW/obj/server`. The kernel layer's HTTP/1 transport binds the binary port and clones that object for every incoming connection. The sections below show what the server object looks like, what it must inherit, how it routes requests, and how an application supports multiple logical apps behind one HTTP/1 port.

**Audience**: an application author who is building an HTTP/1 service on eOS-kernellib, is comfortable with LPC syntax (or reads `docs/lpc-essentials.md` first), and has the platform running locally per `docs/getting-started.md`.

`docs/architecture.md` covers the capability tiers and the `src/usr/System/sys/http_server.c` bootstrap that makes HTTP routing possible. `docs/application-authoring.md` covers the general tier-E patterns for non-HTTP transports. `docs/runtime-primitives.md` covers the platform properties an HTTP/1 application inherits (atomicity, persistence, hot reload, capability separation).

## The mount point

The HTTP/1 bootstrap (`src/usr/System/sys/http_server.c`) registers itself as the binary-port manager during boot. When a TCP connection arrives on the binary port, the bootstrap's `select()` looks up a clonable object at the kernel-defined path `/usr/WWW/obj/server` via `status(path, O_INDEX)` and, if present, clones it as the per-connection server. The clone receives the connection's I/O and is responsible for the entire HTTP/1 interaction with that client.

An HTTP/1 application is therefore an LPC domain at `/usr/WWW/` that supplies a clonable `obj/server.c`. `add_owner("WWW")` happens automatically when the System initd iterates `/usr/[A-Z]*/initd.c` and finds `/usr/WWW/initd.c`. No further wiring at the kernel layer is required.

## Reference application

`examples/http-app/` carries a working reference implementation: a domain initd and a per-connection server with `GET /health`, `POST /echo`, and a 404 fallback. The code in that directory is the canonical example: accurate, compiling, and runnable. To deploy it:

```sh
cp -R examples/http-app src/usr/WWW
```

Then run the driver against `example.dgd` and verify with `curl http://localhost:8080/health`.

Deploying by copy requires a **cold boot**: the System initd iterates `/usr/[A-Z]*/initd.c` only in its boot-time `create()` (`src/usr/System/initd.c`); a restart that restores from a snapshot skips that iteration, so a domain copied in while the platform was down is not compiled on a restore. Boot without a snapshot argument (or `snapshot` first and deploy before a cold boot) when adding a new domain.

The sections below explain what the reference application is doing and why. Read the code in `examples/http-app/obj/server.c` alongside this document.

## Application layout

A minimal HTTP/1 application is two files plus an initd:

```text
src/usr/WWW/
  initd.c           — domain initd; compiles obj/server at boot
  obj/
    server.c        — per-connection HTTP/1 server (clonable)
```

The initd compiles the server master at boot, so that the first incoming connection can clone it without racing against compilation:

```c
/* src/usr/WWW/initd.c */
# include <kernel/kernel.h>

inherit "/usr/System/lib/auto";

static void create()
{
    ::create();
    compile_object("obj/server");
}
```

## The server object

The server object is the clonable that the kernel mount point hands every connection. Its job is to receive and parse the HTTP request (the inherited `Http1Server` does this), dispatch the request to application logic, and send the HTTP response.

The skeleton inherits two libraries and replicates the binary-manager glue that the kernel's user contract requires. The code below shows only the load-bearing structure. The runnable form is in `examples/http-app/obj/server.c`.

### Inheritance and clone setup

```c
# include <kernel/user.h>
# include <type.h>
# include <String.h>
# include "/usr/HTTP/api/include/HttpConnection.h"
# include "/usr/HTTP/api/include/HttpRequest.h"
# include "/usr/HTTP/api/include/HttpResponse.h"
# include "/usr/HTTP/api/include/HttpField.h"

inherit Http1Server;                    /* alias for /usr/HTTP/api/lib/Server1 */
inherit "/usr/System/lib/user";

int received;
private HttpRequest pendingRequest;

static void create()
{
    if (sscanf(object_name(this_object()), "%*s#") != 0) {
        ::create(this_object(), OBJECT_PATH(RemoteHttpRequest),
                 OBJECT_PATH(RemoteHttpFields));
    }
}
```

The `create()` clone check is essential: the master sits idle (no clone-number suffix in `object_name`), and only clones call `::create` with arguments. The three positional arguments wire the inherited `Server1` to use this object as the relay (`this_object()`), with the platform-provided request and fields paths.

### Dispatch

`receiveRequest` is the HTTP/1 library callback the application overrides. The library calls it once the request line and headers parse:

```c
static void receiveRequest(int code, HttpRequest request)
{
    string method;
    mixed cl;
    int length;

    received = TRUE;
    if (code != 0 || !request) return;

    method = request->method();
    if (method == "GET" || method == "HEAD" || method == "DELETE") {
        dispatch(request, nil);
        return;
    }

    cl = request->headerValue("Content-Length");
    length = (typeof(cl) == T_INT) ? cl : 0;
    if (length > 0) {
        pendingRequest = request;
        expectEntity(length);            /* body arrives via receiveEntity */
    } else {
        dispatch(request, nil);
    }
}

static void receiveEntity(StringBuffer chunk)
{
    HttpRequest request;

    if (pendingRequest) {
        request = pendingRequest;
        pendingRequest = nil;
        dispatch(request, chunk);
    }
}
```

`dispatch(request, body)` is the application's routing function. It inspects `request->method()` and `request->path()`, builds an `HttpResponse`, and emits it via the inherited `sendMessage`.

### Building a response

`HttpResponse` is constructed with the HTTP version, the status code, and the status phrase. Headers are added to an `HttpFields` collection and attached via `setHeaders`:

```c
HttpResponse response = new HttpResponse(1.1, 200, "OK");
HttpFields headers = new HttpFields();
headers->add(new HttpField("Content-Type", "text/plain; charset=utf-8"));
headers->add(new HttpField("Content-Length", strlen(body)));
headers->add(new HttpField("Connection", "close"));
response->setHeaders(headers);

StringBuffer message = new StringBuffer(response->transport());
message->append(body);
sendMessage(message);
```

### Binary-manager glue

Six methods bridge the platform's user-tier flow contract to the HTTP/1 connection state machine. They are mechanical: replicate them verbatim from the reference application (`examples/http-app/obj/server.c`):

- `login(str)`: called when a connection arrives, calls `::connection(previous_object())`, `flow()`, and `receiveFirstLine(str)`.
- `flow_receive_message(str, mode)`: defers `receiveBytes(str)` via `call_out`.
- `_logout(quit)`: closes the connection and destructs.
- `flow_logout(quit)`: defers `_logout` via `call_out`.
- `flow_message_done()`: defers `messageDone` via `call_out`.
- `timeout()`: closes the connection if no request has been received.

These methods exist because `Server1` (the library form, inheritable) does not carry them. They live in `/usr/HTTP/api/obj/server1.c` (the clonable form, not inheritable). Section "Inherit from `/lib/`, not from `/obj/`" below explains the constraint.

## Platform contracts

Five platform contracts apply to every HTTP/1 application server. The reference application honors all five. An application that omits one fails to boot, fails at first request, or -- for the last -- silently wedges the platform at the `users` cap.

### Inherit from `/lib/`, not from `/obj/`

`Http1Server` is the library form of the HTTP/1 server. `Server1` (under `/obj/`) is the clonable form. Applications inherit the **library** form (`/usr/HTTP/api/lib/Server1`, aliased as `Http1Server`). The driver object's `inherit_program` hook (kernel-layer LPC, `src/kernel/sys/driver.c`) rejects inheritance from a path that does not contain `/lib/`, a discipline that separates inheritable libraries from clonable objects across the kernel layer. The library form of every HTTP/1 component lives under `/usr/HTTP/api/lib/`. The clonable forms under `/usr/HTTP/api/obj/` are not inheritable.

The consequence is that the binary-manager glue in `/usr/HTTP/api/obj/server1.c` cannot be inherited and must be replicated in the application server. The six methods listed above are that replication.

### Inherit `/usr/System/lib/user` for the user-tier flow

The kernel's binary-port manager invokes the connection's `login`, `flow_*`, and `timeout` methods through `LIB_CONN`. `/usr/System/lib/user` provides the user-tier base for those methods and the `::connection(...)` machinery the binary-manager glue uses. Without inheriting this library, the connection state machine cannot progress past initial setup.

### Never call `::receiveRequest`

The HTTP/1 connection library implements `receiveRequest` as a `relay->receiveRequest` callback on a `relay` object. For an application server, the relay **is** the server itself (`this_object()`, passed to `::create` as the first argument). Calling `::receiveRequest` from inside the override would invoke the library's version on the relay, which is the same object, causing unbounded recursion and a stack overflow. Override `receiveRequest`. Do not chain to the inherited implementation.

### Call `expectEntity` for body-bearing methods

The HTTP/1 connection library does not read request bodies automatically. After the request line and headers parse, the library calls `receiveRequest` and waits in line-receiving mode until the application either responds (via `sendMessage`) or opts into body receipt via `expectEntity(length)`. Calling `expectEntity(length)` switches the connection to raw-byte mode for exactly `length` bytes, after which the library calls `receiveEntity(chunk)` with the body.

The application is responsible for remembering the request that produced the body. The reference application saves it to a `private HttpRequest pendingRequest` member at the moment `expectEntity` is called, and consumes it in `receiveEntity`. That window spans tasks: other requests can run between `expectEntity` and `receiveEntity`, so anything checked at header time gets re-checked when the body is acted on, not trusted from the earlier task (`docs/execution-model.md` What serialization does not give you).

An application that does not call `expectEntity` for `POST`, `PUT`, or `PATCH` requests will accept the request line and headers but never receive the body. The connection stalls until the client times out.

For chunked transfer encoding (`Transfer-Encoding: chunked`), use `expectChunk` instead of `expectEntity`. WebSocket framing has its own opt-in (`expectWsFrame`). The same pattern applies.

### Release each completed request with `doneRequest()`

When a response is complete, the server calls `this_object()->doneRequest()`: the flow layer completes the request cycle -- disconnecting when the request side asked for closure, re-arming line mode otherwise. The disconnect is server-initiated, not a reaction to the client: a non-persistent response puts the connection in `MODE_DISCONNECT`, the kernel connection object closes it promptly under its own short grace timeout, and the `users` slot recycles without waiting on anything the client does. The call routes through `this_object()->` because the flow layer verifies the caller is the server object.

Omitting the call strands the connection mid-request: nothing disconnects, and each request holds one of the `users` table's slots until the flow layer's 60-second inactivity timeout reaps it -- that timeout is the idle backstop for a connection `doneRequest()` never released, not the mechanism a normal completed exchange closes through. Under load that outpaces that reclaim rate, the `users` cap exhausts, and at the cap the driver silently stops answering every port -- new connections complete their TCP connect and wait unserviced in the 64-entry listen backlog until a slot frees, with nothing logged (`docs/execution-model.md` Under sustained load; `docs/operations.md` Common failure modes carries the triage row). A streaming response is the deliberate exception, and it has an entry point of its own: a server holding a connection open for pushed frames (`docs/composite-applications.md` The event streams) calls `this_object()->sendStreamResponse(response)` rather than sending the head itself, and does not release the connection until the stream ends. That entry point is what makes the exception safe, and it does two things the hand-sent head does not. It re-arms input for the stream's life, so a peer that closes is discovered on the next read instead of going unnoticed while the connection object outlives it. And it suspends the inactivity timeout, which measures inbound silence -- exactly what a stream is expected to have -- and would otherwise disconnect a healthy stream a fixed 60 seconds after the request that opened it, whatever the stream was doing. The suspension lasts as long as the stream and no longer: `doneRequest()` lifts it and the timeout resumes from that moment, so a connection returned to ordinary handling is reapable again. Neither mechanism covers a peer that vanishes without closing at all, which remains the application's to probe for.

## Multiple applications on one port

The platform mount point is a single path: `/usr/WWW/obj/server`. To run more than one logical application behind one HTTP/1 port, the `/usr/WWW/` server dispatches by route prefix to handlers registered by other domains:

- `/usr/WWW/sys/router.c`: a registry mapping route prefixes to handler object paths.
- `/usr/WWW/obj/server.c`: queries the registry from its dispatch and relays to the matching handler.
- `/usr/Inventory/sys/handler.c`: an application handler that registers its prefixes with `/usr/WWW/sys/router` at boot.

This pattern ships runnable: `examples/composite-app/` carries exactly these files (the WWW part deploys the registry and routing servers, the Inventory part a registering application domain), and [composite-applications.md](composite-applications.md) walks the seams. The kernel layer is indifferent to which pattern an application chooses; the single-application reference and the router pattern rely on the same platform contracts.

### The routed-handler contract

Every handler behind the route registry implements one narrow contract, and this section is its reference home:

```c
mixed *handle(string method, string path, string body,
              string authorization)
    -> ({ code, phrase, contentType, body })
```

A handler may append an optional fifth element -- a mapping of extra response header name : value pairs -- when a resource needs a header beyond the defaults. The routing server stays the only object that touches `HttpRequest` / `HttpResponse` wire objects: handlers see strings and return strings. A handler error becomes a 500 without breaking the connection contract. The worked walkthrough of the seam, on both of its sides, is [composite-applications.md](composite-applications.md) Reading the example in stages. The fifth element is also the mechanism a cookie-bound session rides on -- `docs/common-tasks.md` Bind a session to a browser with a cookie.

**The requesting connection's peer address is opt-in, not part of the signature.** During `handle()`, `previous_object()` in the handler *is* the dispatching server clone (`/usr/WWW/obj/server.c` or its TLS variant), so a handler that needs the address -- per-source rate limiting, audit keying -- calls `previous_object()->query_peer_address()` to get it: the connection's IP (or nil if no connection is live). The query is public and unguarded -- it hands the handler nothing it does not already implicitly have, since the caller is by construction the handler this same request was relayed to. Adding it to the narrow four-argument `handle()` signature would have broken every existing handler; the opt-in query leaves the contract alone. Treat the address like any other request-scoped datum: it keys decisions and rate limits fine, but persisting it into durable daemon state carries it into the next statedump, so weigh that against the retention posture in [security-posture.md](security-posture.md).

## Cross-domain initialization order

The System initd compiles `/usr/[A-Z]*/initd.c` alphabetically, after a fixed `TLS`, `HTTP`, `LPC` prefix. An application initd that needs to call into another user-layer domain at compile time may run before that domain's initd has compiled. To defer registration until the System initd has finished iterating all domains, use a `call_out` of duration 0:

```c
/* src/usr/Counter/initd.c — registers with the WWW router */
inherit "/usr/System/lib/auto";

static void create()
{
    ::create();
    call_out("registerWithWWW", 0);
}

static void registerWithWWW()
{
    /* Safe: all initd iterations have completed. */
    "/usr/WWW/sys/router"->register("/counter", "/usr/Counter/obj/handler");
}
```

The 0-second `call_out` runs after the System initd commits, which is after every user-layer domain's `create()` has run. Use this pattern for any cross-domain registration where compilation order (the `TLS`, `HTTP`, `LPC` prefix followed by the alphabetical remainder) would otherwise leave a dependency unsatisfied.

## API signatures

This section is the signature home for the HTTP API classes; for other callable kinds, the router is `docs/kernel-reference.md` Where signatures live.

The signature reference for the HTTP API classes under `src/usr/HTTP/api/lib/`. The canonical-name `#define`s (`HttpRequest`, `Http1Server`, and the rest) come from the headers under `src/usr/HTTP/api/include/`. The source files are authoritative; internal protocol machinery (the parsing state machine in `Connection1.c`) is omitted here.

### `HttpRequest` (`src/usr/HTTP/api/lib/Request.c`) and `HttpResponse` (`src/usr/HTTP/api/lib/Response.c`)

The message value types. Both serialize themselves with `transport()`.

- `create(float version, string method, string scheme, string host, string path)` -- construct a request from components
- `create(float version, int code, string comment)` -- construct a response with a status line
- `void setHeaders(HttpFields headers)` -- attach a headers collection (both classes)
- `mixed headerValue(string str)` -- a header's value by name, or nil (both classes)
- `string transport()` -- the message serialized to HTTP wire format (both classes)
- request accessors: `float version()` / `string method()` / `string scheme()` / `string host()` / `string path()` / `HttpFields headers()`; the request also has `void setHost(string host)`
- response accessors: `float version()` / `int code()` / `string comment()` / `HttpFields headers()`

The `RemoteHttpRequest` / `RemoteHttpResponse` / `RemoteHttpFields` subclasses parse wire input; applications pass their object paths to the server and client constructors and do not use them directly.

### `HttpField` and `HttpFields` (`src/usr/HTTP/api/lib/Field.c`, `Fields.c`)

A single header and the ordered header collection.

- `HttpField`: `create(string name, mixed value, varargs mixed *params)`; `void add(mixed *value, varargs mixed *params)` -- append to an array-valued field (errors otherwise); `int listContains(string str)` -- search a comma-separated value list (the stored value is lowercased for the comparison; pass `str` in lowercase); `string transport()`; accessors `string name()` / `string lcName()` / `mixed value()` / `mixed *params()`
- `HttpFields`: `create()`; `void add(HttpField field)` -- errors on a duplicate singular field, merges array-valued ones; `void del(HttpField field)`; `HttpField get(string name)` -- case-insensitive; `string transport()`; inherits `Iterable`. The `addField` / `addFieldList` create-and-add conveniences are `static` (reachable from inheritors, not on an external `HttpFields` reference); external callers build with `add(new HttpField(...))`

### `Http1Server` (`src/usr/HTTP/api/lib/Server1.c`)

The inheritable per-connection server library; the mount-point object inherits it beside `/usr/System/lib/user` (see The server object above).

- `create(object server, string requestPath, string headersPath)` -- bind the relay object (normally `this_object()`) and the wire-parsing classes (`OBJECT_PATH(RemoteHttpRequest)`, `OBJECT_PATH(RemoteHttpFields)`)
- the application overrides: `void receiveRequest(int code, HttpRequest request)` -- REQUIRED; nonzero `code` is a protocol-level error status, and the override must not chain to the inherited implementation; `void receiveEntity(StringBuffer chunk)` -- the request body, called only after `expectEntity`; `int inactivityTimeout()` -- idle seconds before disconnect (default 60)
- the application calls: `void expectEntity(int length)` -- ask for a body of `length` bytes; `void expectChunk(varargs string compression)` -- opt into chunked transfer (`"gzip"`, `"deflate"`, or nil; decompression requires the host driver's gunzip/inflate kfuns, and without them chunks arrive still compressed); `void sendResponse(HttpResponse response)` -- serialize and send a response, detecting `Transfer-Encoding` / `Content-Length` to hold the connection for a body; `void sendMessage(StringBuffer chunk, varargs int quiet, int hold)` -- send raw message data (`hold` buffers for batching); `void sendStreamResponse(HttpResponse response)` -- send the head of a response that does not end with its head, and hold the connection open for pushed frames; `void doneRequest()` -- finish the exchange (the connection persists or closes per HTTP/1.1 negotiation)

**Opening a stream: `sendStreamResponse` and the output-only contract.** A server that holds a connection open for pushed frames sends its head through `this_object()->sendStreamResponse(response)` rather than building `response->transport()` and calling `sendMessage` itself -- through `this_object()->` for the same reason `doneRequest()` is, because the flow layer verifies the caller is the server object. The entry point exists because the hand-sent head silently omits two things. It re-arms input for the stream's life, so the peer's close is discovered on a read; input is otherwise blocked from the inbound message until the response completes, and a response that never completes never lifts it. And it suspends the inactivity timeout, which measures inbound silence and would otherwise disconnect the stream 60 seconds after the request that opened it however healthy the stream is. `doneRequest()` lifts both together: the timeout resumes from that moment rather than from the original request, so a connection returned to ordinary handling is reapable again, and a server that ends a stream by destructing the connection instead simply never gets there. **For the stream's life the connection is output-only.** A byte the client sends on it is an HTTP protocol error: the flow layer reports it to the relay through `receiveError` and disconnects. This is not a stream-specific idiom -- it is what `idle()` already means for a persistent client sitting between responses -- and it follows from HTTP/1.1 request ordering rather than from convenience, since a request queued behind a response that never ends could never be answered, and accepting those bytes while never replying is indistinguishable at the client from serving them. Bidirectional traffic belongs on the WebSocket path below, not on a second framing over an endless chunked response. The error semantics attach only to a declared stream: an ordinary response leaves input blocked and pipelining intact, and the platform cannot infer the declaration from the wire, since a chunked response that ends promptly looks exactly like one that never will.

### `Http1Client` (`src/usr/HTTP/api/lib/Client1.c`)

The inheritable HTTP/1 client library. The first in-tree consumer is `examples/composite-app/Inventory/obj/client.c`, which composes it with `/usr/HTTP/api/lib/BufferedConnection1` (driver-level connection kept raw, framing internal) -- start there rather than from `obj/client1.c`, whose plain driver-line-mode shape has documented latent defects (Outbound connections below).

- `create(object client, string host, int port, string responsePath, string headersPath)` -- bind the relay, name the wire-parsing classes, and connect
- the application overrides: `void receiveResponse(HttpResponse response)` -- REQUIRED, the parsed response; as with the server's `receiveRequest`, the override must not chain to the inherited implementation (the same relay dispatch would recurse); `void connected()` / `void connectFailed(int errorcode)` -- connection outcome callbacks; `int inactivityTimeout()` -- default 120
- the application calls: `void sendRequest(HttpRequest request)`; `void expectEntity(int length)` and `void expectChunk(varargs string compression)` -- receive the response body; `void doneResponse()` -- finish the exchange

### `Http1TlsServer` and `Http1TlsClient` (`src/usr/HTTP/api/lib/TlsServer1.c`, `TlsClient1.c`)

TLS-wrapped variants; each dual-inherits its plain-HTTP class plus a buffering connection layer, so the `Http1Server` / `Http1Client` override and call surfaces above still apply. Existence-and-shape:

- `Http1TlsServer`: `create(object server, string certificate, string key, string requestPath, string fieldsPath, string tlsServerSessionPath)` -- certificate and key are PEM strings, the last argument is the object path of the TLS server-session class to instantiate; `tlsAccept(string str, varargs int reqCert, string hosts...)` -- begin the handshake (`hosts` filters SNI; `reqCert` is accepted but currently a no-op, as client-certificate requests are unimplemented in the shipped TLS session); `tlsReceive(string str)`; `tlsClose(int quit)`; `sendMessage(StringBuffer str, varargs int quiet, int hold)` -- encrypt and send (`hold` buffers for batching); `string host()` -- the SNI hostname
- `Http1TlsClient`: `create(object client, string address, int port, string responsePath, string fieldsPath, string tlsClientSessionPath)`; `tlsConnect(varargs string host)` -- handshake, optional SNI hostname; `tlsReceive(string str)`; `tlsClose(int quit)`; `sendMessage(StringBuffer str, varargs int quiet, int hold)`

The TLS layer is inert unless the host driver provides secure randomness (see `docs/operations.md` on `KF_SECURE_RANDOM`). `examples/https-app/` is the reference `Http1TlsServer` subclass, cloned per connection by the HTTPS bootstrap on the labeled `https` port (`docs/operations.md` Network boundary and transport security); no client subclass exists yet.

### `Connection1` flow surface (`src/usr/HTTP/lib/Connection1.c`)

The HTTP/1.x protocol base both server and client inherit. Beyond the functions surfaced above, the flow controls an application may reach:

- `void expectWsFrame()` -- switch to WebSocket frame receipt
- `void sendChunk(StringBuffer chunk, varargs string *params)` / `void endChunk(varargs string *params, HttpFields trailers)` -- emit chunked transfer encoding. Passing a params array (empty is fine) opts into chunk framing; nil params sends the buffer raw. First in-tree consumer: the composite example's server-sent-event streams (`docs/composite-applications.md` The event streams)
- `void sendWsChunk(int opcode, int flags, varargs int mask, StringBuffer chunk)` -- emit a WebSocket frame
- `void terminate()` -- break the connection
- `int persistent()` / `int webSocket()` -- negotiated-state accessors

**Protocol errors reach the relay through `receiveError`, and nothing implements it.** `void receiveError(string error)` is the relay callback the flow layer calls when a connection fails at the protocol level: a malformed request line, a bad chunk or WebSocket frame header, or a byte arriving on a connection that is output-only at the time (a declared stream, or a persistent client sitting between responses). It is called at six sites in `src/usr/HTTP/lib/Connection1.c` and implemented nowhere in this tree -- not by the example servers, not by the loopback clients, not by the api objects. A call to a function an object does not define is a silent no-op, so this is a gap in notification rather than a fault: the connection is disconnected either way, and today the disconnect is the whole observable contract. A relay that wants to know a protocol error occurred, rather than only finding the connection gone, implements the callback; one that does not will wait for a notification that never arrives. This is not specific to streams -- all six sites behave the same way.

**The WebSocket frame surface is complete and unreached.** `expectWsFrame()`, `sendWsChunk()` and `webSocket()` are implemented, and nothing in this tree opens a WebSocket: no server negotiates the upgrade, so the frame receipt and continuation paths below them have never run and no regression covers them. They are not scaffolding -- the framing, the masking and the negotiated-state accessors are all there -- but the first server written against them is also their first test, so expect the gaps only a consumer finds. The input block described above is not one of them: `set_mode` clears the blocked flag before applying any mode below `MODE_UNBLOCK`, and the frame paths set `MODE_RAW` as they read, so the block lifts on the ordinary path without an explicit `MODE_UNBLOCK`. The partial-frame continuation in `Connection1.c` is the one place that re-arms input explicitly, for a frame split across reads.

**Streaming teardown: the doneChunk drain contract.** `sendChunk`/`endChunk` defer through a zero-delay `call_out`, and the write they trigger completes as a later network event -- the send is never done by the time the call that issued it returns. Ending a pushed stream is therefore two steps, not one: send the terminating (length-0) chunk, then wait for the relay callback `void doneChunk(varargs int final)` before tearing the relay object down. `Connection1`'s `messageChunk()` calls `relay->doneChunk(final)` every time `outbuf` fully drains, not only on the final drain -- a stream that pushed several frames sees several `doneChunk` calls before the terminating chunk's own drain -- but `final` is `TRUE` on exactly one of them: the drain that empties `outbuf` after the terminating chunk `endChunk` queued has actually left it, and `FALSE` on every other. A relay that destructs on the first (or any) `doneChunk` call, or that destructs itself in the same task as `endChunk()` without waiting for `doneChunk` at all, drops data: bytes still in `outbuf` die with the object, the peer is left half-open with no EOF, and pushes wrapped in `catch` surface nothing. The relay gates teardown with its own closing flag AND `final` -- set the flag when sending the terminating chunk, destruct only when `doneChunk` fires with the flag set and `final` true -- so a mid-stream drain, even one racing a write already in flight when the flag went up, is a no-op, and only the terminal drain tears down. This holds even when the terminating chunk is the only thing ever written (an already-idle stream): `endChunk` is itself deferred, so the drain signal still arrives asynchronously after that chunk flushes, never inline with the call that sent it. The composite example's `end_stream()` / `doneChunk()` pair (`examples/composite-app/WWW/obj/server.c`, duplicated in `obj/tls_server.c`) is the worked form; `docs/composite-applications.md` The event streams covers the broker side. Existing relays that implement the older zero-argument `doneChunk()` need the `varargs int final` parameter added: under strict typechecking (`typechecking=2`), `Connection1` always passes the argument now, and a relay signature that does not accept it errors loudly on the first drain rather than silently misreading the call.

## Outbound connections

The platform can initiate connections outward, and the surface is smaller and less proven than the inbound one. Stated plainly:

**What ships.** `Http1Client` (and its TLS variant `Http1TlsClient`) compiles at boot: an inheritable client library whose `create(object client, string host, int port, string responsePath, string headersPath)` initiates the connection, with the signatures in API signatures above. The first in-tree consumer is `examples/composite-app`'s loopback test client (`Inventory/obj/client.c`), and being first it surfaced three latent defects in the plain-client path (a double connect in `obj/client1.c`, a driver-level `MODE_BLOCK` nothing lifts, and a line-framing race on single-segment responses -- all documented in that client's header). Adopt the shape that works: compose `Http1Client` with `/usr/HTTP/api/lib/BufferedConnection1` and keep the driver-level connection raw, as that client and the TLS variants do.

**The call chain and its gate.** An application cannot open a socket directly: the kernel auto's `connect()` is gated to the kernel's connection machinery, and the socket opens through a kernel connection object bound to a user object -- the same user-library pattern as inbound (`docs/application-authoring.md` Non-HTTP transports). Inheriting `Http1Client` beside `/usr/System/lib/user` is the packaged form of that route.

**The callback lifecycle.** `connect` is fire-and-forget; no call blocks. The outcome arrives as callbacks: `connected()` on success, `connectFailed(int errorcode)` on failure, with the error codes in `src/include/connect.h` (`CONNECT_REFUSED`, `CONNECT_HOST_UNREACH`, `CONNECT_NET_UNREACH`, `CONNECT_TIMEOUT`, and the unspecified `CONNECT_FAILURE`). Response data then arrives through the flow contract as new tasks -- every received chunk is its own task under run-to-completion (`docs/execution-model.md`), so a pending response never holds a task open. Because each callback is its own task, state read before `connect()` may be stale by the time `connected()` or the response callback fires -- re-validate there, not from the pre-connect read (`docs/execution-model.md` What serialization does not give you).

**Timeouts.** Two exist, one is yours: the established-connection inactivity timeout is the client class's `inactivityTimeout()` override (default 120 seconds), while the pending-connect timeout is the operating system's TCP timeout, which the host driver detects and surfaces as `connectFailed(CONNECT_TIMEOUT)` -- there is no LPC-side knob for it. The idiom for a request deadline is a `call_out` armed when the request is sent, cancelled in `receiveResponse`; if it fires first, `terminate()` the connection and treat the exchange as failed.

**The atomic envelope.** How an in-flight outbound connect interacts with an enclosing atomic function is undocumented and untested today: no doc states whether the initiation is deferred, refused, or performed immediately, and no shipped code initiates one from atomic context. Treat it in the same register as the platform's other unproven interactions (`docs/operations.md` Open empirical questions): do not initiate outbound work inside an atomic function until someone has proven the behavior.

The roadmap's transport posture carries the activation status for the outbound clients (`docs/runtime-platform-roadmap.md` Transport posture).

## Where to next

- [`docs/getting-started.md`](getting-started.md): install DGD, run the example configuration.
- [`docs/architecture.md`](architecture.md): capability tiers, daemons, kernel-layer libraries.
- [`docs/application-authoring.md`](application-authoring.md): general tier-E patterns for non-HTTP transports.
- [`docs/runtime-primitives.md`](runtime-primitives.md): the platform properties an HTTP/1 application inherits (atomicity, persistence, hot reload, capability separation).
- [`examples/http-app/`](../examples/http-app/): runnable reference application.
- [`src/usr/System/sys/http_server.c`](../src/usr/System/sys/http_server.c): the kernel-side bootstrap that mounts `/usr/WWW/obj/server`. Its source comments document the platform-internal asymmetries (the `find_object` vs `status(O_INDEX)` choice, the `inherit_program` `/lib/` constraint).
- [`src/usr/HTTP/api/lib/Server1.c`](../src/usr/HTTP/api/lib/Server1.c) and [`src/usr/HTTP/lib/Connection1.c`](../src/usr/HTTP/lib/Connection1.c): the HTTP/1 library implementation that an application server inherits and overrides.
