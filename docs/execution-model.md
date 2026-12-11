# Execution model

The platform runs one task at a time, to completion, with no preemption. This document states that model precisely enough to reason about concurrency, latency, and ordering; the mechanics behind each piece are documented where they live and linked below rather than repeated here.

**Audience**: an application author or evaluator reasoning about concurrency, latency, and ordering: deciding whether a piece of work fits inside one task, whether it needs `call_out` chunking, or what "the platform is slow" actually means here.

## What starts a task

A task begins when the host driver calls into LPC. The triggers:

- **Input on a connection.** A new connection (`telnet_connect` / `binary_connect` / `datagram_connect` in `src/kernel/sys/driver.c`) or a line of input on an existing one (`receive_message`, threaded through `src/kernel/lib/connection.c` to the user object) each start a task.
- **A `call_out` firing.** The scheduling call returns immediately; the deferred call runs later as its own task (`docs/lpc-essentials.md` Deferred work: call_out).
- **Boot initialization.** The cold-boot initd cascade (`src/usr/System/initd.c`'s `create()` and everything it compiles) runs as the driver's own call into LPC (`docs/architecture.md` Boot sequence).
- **A driver hook.** Host-level events the driver reports into LPC include a kill signal (`interrupt()`), a library recompile (`recompile()`), and a program removal (`remove_program()`). Each arrives as a call into `src/kernel/sys/driver.c`, "the object DGD calls into for fundamental events" (`docs/architecture.md` Boot sequence).

Whatever the trigger, exactly one task is running in the process at any instant.

## Run to completion

A task runs to completion before the next one begins. There is no preemption and no interleaving: LPC has no threads (`docs/lpc-essentials.md` Deferred work: call_out), and the driver never suspends one task's call stack to service another. The doc set's glossary names this same execution-time unit a *timeslice*: "the execution-time unit DGD's scheduler uses between atomic operations" (`docs/glossary.md` timeslice). It also states the boundary from the persistence side: statedumps occur between timeslices, never inside an atomic operation (`docs/persistence.md` The statedump cycle).

This single serialization point is why application code needs no locks: two callers contending for the same state never run at the same instant, so a write always sees the prior write's committed result, not a torn intermediate. It is the foundation of the multi-agent-coherence primitive. See `docs/runtime-primitives.md` §7, whose demonstration is exactly two tasks racing for one resource and losing the race deterministically rather than corrupting it.

## What serialization does not give you

The no-locks guarantee is scoped to one task. Within a task, no other code runs; between tasks, anything can. A logical operation that spans a task boundary re-admits the interleaving the single task removed: other tasks run between your first task and its continuation, and state read in the first may be stale by the second.

The platform ships several surfaces that split one logical operation across tasks, and each is a place this bites:

- **`call_out` chunking slices** (The price below; `docs/application-authoring.md` Spreading work across timeslices): every fired slice is a fresh task, and other tasks run between slices.
- **HTTP body receipt** (`docs/http-applications.md` Call `expectEntity` for body-bearing methods): the request line and headers parse in one task, the body arrives in another, and the application itself carries state between them (the `pendingRequest` idiom).
- **Outbound-connection callbacks** (`docs/http-applications.md` Outbound connections): the connect, response, and close callbacks are each their own task.
- **Merry `$delay()` continuations** (`docs/merry-language.md`): the resume re-enters the script later, in a new task.

The discipline: make the decision and the write share one task -- re-read and re-validate at write time instead of acting on values a prior task read. `examples/chat-app` demonstrates the read-at-write-time half directly: `claim_slot` reads the member list at the instant it writes, so a second caller sees the first's committed result and yields (phase 9), while `claim_slot_stale` writes from a snapshot captured earlier and reproduces the lost update (phase 9b) -- `examples/chat-app/obj/room.c` carries both. That contrast runs within one task there; across a task boundary it is the same discipline against a stronger adversary, because now another task really does run between your read and your write. And if mid-operation state must never be visible to other tasks, the operation cannot span tasks at all -- shrink it into one, because there is no lock to take.

## The price: head-of-line latency

Serialization has a cost: a long-running task delays every other task waiting behind it, including other connections' input, other `call_out`s due to fire, and the next boot step. Nothing else in the process runs until the current task returns or errors.

Two things bound that cost instead of letting it become a hang:

- **The tick budget.** Every task runs under a per-owner resource ceiling. Exceeding it raises `Out of ticks` rather than blocking the platform indefinitely. This turns a runaway computation into an error, not a stall. The mechanics are in The tick budget, mechanically, next.
- **`call_out` chunking.** For work that legitimately needs more than one task's budget, the standard idiom is to process a bounded slice, save a cursor, and re-arm with `call_out` for the next slice. Each slice is its own task with a fresh budget, so long work proceeds without holding up the queue for its whole duration. Worked example: `docs/application-authoring.md` Spreading work across timeslices.

The budget also prices a fit boundary. In-image code is interpreted, and a full default budget is roughly 90-120 ms of driver wall clock on the measured hardware (`docs/configuration.md` Concurrency, measured twice) -- each such task holding the whole image's queue while it runs. That is why CPU-bound computation is an anti-fit in-image (`docs/evaluating.md` Fit and anti-fit): chunking spreads the cost across the queue but does not shrink it, and the escape valves are a client at the transport boundary or a host-driver kfun extension.

One stall lives outside both bounds: the statedump pause. When the image writes -- on each dump of whatever cadence the deployment runs, or an explicit one -- the runtime itself briefly blocks, and no tick budget meters it because it is not a task running. It recurs by design and scales with image size; its measurements and the sizing trade are priced in `docs/operations.md` Availability and data-loss model.

## The tick budget, mechanically

The mechanics behind the bound above, derived from the driver and kernel source (`src/kernel/lib/auto.c` `call_limited`, `src/kernel/sys/resource_daemon.c`, and the driver's interpreter):

- **What a tick is.** The driver's unit of execution cost, charged as code runs: every function call costs a fixed overhead, every loop iteration is charged on the backward jump, global-variable reads and writes are charged per access, and aggregate operations (constructing or spreading arrays and mappings, expensive kfuns like `crypt` or `parse_string`) are charged in proportion to the data size. The exact per-operation costs are driver internals and may change between driver versions. The model to internalize is *work costs ticks, and data-proportional work costs data-proportional ticks*.
- **Where the budget comes from.** The kernel routes every call into non-kernel code through `call_limited`, which asks the resource daemon for the owner's limits and runs the call under an `rlimits` envelope. The platform-wide default ceiling is 20,000,000 ticks per execution (the `ticks` resource, set at boot in `src/kernel/sys/driver.c`). An operator can lower or raise a specific owner's ceiling with `quota <owner> ticks <limit>` (`docs/admin-console.md` Managing resources). Application code cannot raise its own budget: the driver consults the kernel's `runtime_rlimits` gate for any non-kernel `rlimits` use, and the gate refuses requests for more than what remains. (Merry scripts cannot use `rlimits` at all: the grammar rejects it -- `docs/merry-language.md`.)
- **What exhaustion does.** Running past the budget raises `Out of ticks` in the offending call. The error propagates like any other: mutations roll back only when the error unwinds through an `atomic` function (outside one, what the call already changed stands), the platform keeps running, and other owners are unaffected. The budget is the platform's containment of runaway code: an unbounded loop costs its owner an error, not the system its liveness.
- **Atomic functions cost double.** On entry to an `atomic` function the remaining tick budget is halved (restored at commit or rollback). Budget for an atomic operation accordingly: a traversal that fits comfortably outside `atomic` may exhaust inside it.
- **Watching consumption, and the quota mindset.** The resource daemon records ticks consumed per owner into a decaying usage counter (10% decay per hour by default), including consumption on calls that ended in an error; operators read it with `rsrc ticks` (per-owner usage, ceiling, and throttle threshold) and can set a usage throttle (`quota <owner> ticks usage <float>`): an owner whose decayed usage exceeds the threshold is clamped to effectively no computation until usage decays back under it. Per-owner quotas cover more than ticks -- objects, call_outs, and stack depth, all of which `quota <owner>` lists -- and the practical readings for an author: a callout-quota error means the design leans on unbounded deferral; an `Out of ticks` in normal operation means a traversal needs the chunking idiom (`docs/application-authoring.md` Writing tick-aware code), not a bigger quota; a quota raise is right only when the workload is legitimately that large and the operator owns the decision. The investigation sequence when an owner is eating the platform is `docs/admin-console.md` Debugging a stuck platform.

## Under sustained load

What gives when offered load exceeds drain rate, stated from driver source, with the measured side in `docs/configuration.md` Limits and capacity:

- **Input queues in the transport, not the image.** While a task runs, the driver reads no connection input: arriving bytes wait in the OS socket buffer, and TCP backpressure -- not platform memory growth -- is what slows a sender. The driver's own per-connection input buffer is small and fixed (2 KiB telnet, 8 KiB binary), refilled only between tasks.
- **Input can be deliberately paused per connection.** The connection layer's `MODE_BLOCK` applies the same backpressure on demand (`block_input`). The HTTP layer blocks input on every inbound message and lifts it with `MODE_UNBLOCK` when the response completes, so the lift is tied to that completion and to nothing else -- no timer resumes input on its own. A response that deliberately never completes must therefore re-arm input for itself, which is what the streaming entry point `sendStreamResponse()` does for the stream's life (`docs/http-applications.md` Release each completed request with `doneRequest()`). A streaming head sent by hand instead leaves the connection input-blocked until the stream ends, and with no read the driver never discovers a peer that has gone away. **One more member of this class is latent, and only because nothing reaches it yet.** A datagram connection blocks the same way -- `flow_receive_datagram` returning true maps straight to `MODE_BLOCK` in `src/kernel/lib/connection.c` -- and the tree contains no implementor of that callback anywhere, so the first one written makes the block real and its lift that implementor's to arrange. Two things lift a block: an explicit `MODE_UNBLOCK`, which is what the HTTP layer uses, and any ordinary mode change, because `set_mode` clears the blocked flag before applying any mode below `MODE_UNBLOCK`. A protocol that switches between line and raw receipt gets the second without asking; a datagram user switches mode for no other reason, so it gets neither unless it asks. Naming it here is the cheap half of the lesson the streaming case taught expensively -- that a block with no arranged lift is found by a consumer in production, not by reading.
- **Output buffers in the image, and the application layer's share is unbounded.** The driver caps its per-connection output string, but the HTTP connection library above it accumulates a `StringBuffer` with no cap. A consumer that drains slower than the application emits -- a slow server-sent-events subscriber is the canonical case -- grows that buffer in image memory for as long as the connection lives. No shipped policy caps or sheds it, and the console cannot end a specific connection: no verb exists, transport connection objects are kernel-owned and not destructible from the operator surface, and HTTP connections are not even enumerable there. The buffer lives exactly as long as the connection -- it empties at the client's pace and dies with the client's close, the application's own teardown, or a platform restart (`docs/operations.md` Network boundary and transport security names the perimeter controls and the locked-out recovery path). The application-side countermeasure -- track the backlog by high-water mark, shed the lagging subscriber by teardown -- is the worked pattern in `docs/composite-applications.md` Bounding a lagging subscriber.
- **The `users` table is the connection ceiling, and hitting it is silent.** At the cap the driver stops accepting connections; observed from a client, the TCP connect completes into the listening socket's 64-entry backlog and nothing answers until a slot frees and the driver accepts it, and nothing is logged platform-side. Alert on the users count before it gets there (`docs/operations.md` Monitoring signals), and treat a climbing count under flat traffic as a connection leak (`docs/operations.md` Common failure modes).
- **The `call_outs` table errors at its cap.** Scheduling past it raises `Too many callouts`: the deferred-work backlog is bounded by config, and the producer sees the refusal.
- **One task still holds everything, but the hold is bounded.** No preemption exists (Run to completion above), so a saturated queue of near-budget tasks is the worst sustained case: the tick budget bounds any single task's hold, and the measured price of that worst case -- what a probing client observes while the queue is saturated -- is in `docs/configuration.md` Limits and capacity beside the throughput figures.

## Atomicity is inside a task, not instead of it

An `atomic` function is a rollback envelope *inside* a task, not a second serialization mechanism. Declaring a function `atomic` does not change when it runs or whether it can be interrupted (every task already runs uninterrupted). It changes what happens if the function errors: its dataspace mutations, and its nested calls', roll back as a unit instead of leaving a partial write in place (`docs/lpc-essentials.md` Atomicity). A task with no `atomic` function anywhere on its call stack still runs to completion. It just has no rollback if it errors partway through a mutation.

One task's lifecycle, with the atomic envelope as an optional inner boundary:

```mermaid
flowchart TD
    T1["Task begins: host driver calls into LPC"]
    T2["Task runs to completion, no preemption"]
    A1["Atomic function entered: rollback envelope inside the task"]
    A2{"Atomic function errors?"}
    A3["Mutations and nested calls commit"]
    A4["Mutations and nested calls roll back as a unit"]
    T3["Task returns or errors; run-to-completion holds either way"]

    T1 --> T2
    T2 --> A1
    A1 --> A2
    A2 -->|No| A3
    A2 -->|Yes| A4
    A3 --> T3
    A4 --> T3
    T2 -->|no atomic function on the call stack| T3
```

## Deferred work ordering

A `call_out` scheduled during a task does not run inside that task, however short the delay: the scheduling call returns, the current task finishes, and the deferred call fires afterward as a new, independent task. It is an ordinary, non-atomic call unless the called function is itself declared `atomic` (`docs/lpc-essentials.md` Deferred work: call_out). `docs/dispatcher.md` names the new-task fact directly for an observer's `$delay` continuation: "the rest of the source resumes `seconds` later in a fresh `call_out` (a new task, a new dispatch batch)". The platform's logging facility depends on the same ordering for correctness: `logd` cannot write synchronously from inside an atomic dispatch, so it buffers the line and schedules `call_out(0)`, and the buffered batch is flushed to disk in that later, non-atomic task (`docs/operations.md` Logging and diagnostics). A `call_out(0)` fired from inside a task is not "immediate". It is "next", after the current task and anything already ahead of it in the queue.

## Which ready task runs next

When several tasks are ready at once -- connections with pending input and `call_out`s past their due time -- admission order comes from the driver's main loop, stated here from driver source the way the tick-budget mechanics above are. The loop cycles through fixed phases: any pending driver interrupt, then the connection phase, then the call_out phase.

- **One connection input task per cycle.** The connection phase services at most one `receive_message` per pass, choosing the connection by round-robin over the live-connection list. The rotation cursor persists across cycles, so one busy connection cannot starve the others -- but which specific connection wins a given pass depends on the cursor's history, not on whose input arrived first.
- **Due call_outs drain as a batch.** The call_out phase harvests everything past due and runs the whole batch to completion, one task each, before the loop returns to the connection phase. Call_outs with earlier due times run before later-due ones as a consequence of the queue structures.
- **Same-delay order is explicitly unguaranteed.** Two call_outs due at the same moment run in an order the driver refuses to pin -- its own changelog states that "no actual calling order for same-delay callouts can be guaranteed". The current implementation happens to preserve creation order among whole-second delays due in the same second, and to run whole-second entries before millisecond-precision ones due within that second; both are artifacts of the harvest sequence, not contract.
- **The loop never blocks while work is due.** Pending immediate call_outs force a zero timeout on the connection poll, so a due call_out waits only on tasks ahead of it, never on an idle wait.

The interleaving under simultaneous readiness, then: one connection's input task, then every currently-due call_out back to back, then the next connection's input task -- each a complete task under Run to completion above. The phase cycle is the current driver's shape and, like the per-operation tick costs, may change between driver versions; what to build on is the weaker durable statement: across tasks you did not explicitly chain (a `call_out` scheduled from inside the task that precedes it), admission order is unspecified -- do not write order-dependent code across tasks. The re-read-at-write-time discipline of What serialization does not give you above is the remedy here too, and `docs/runtime-primitives.md` §6 flags the same question's multi-subscriber face (delivery order among observers) as open work.

## Where to next

- [`docs/runtime-primitives.md`](runtime-primitives.md) §7: the multi-agent-coherence primitive this serialization point provides, with its demonstration and open work.
- [`docs/application-authoring.md`](application-authoring.md) Writing tick-aware code: the author-facing `call_out` chunking idiom, with the worked slice example.
- [`docs/http-applications.md`](http-applications.md) Outbound connections: how an initiated connection's callbacks arrive as new tasks under this model, and the request-deadline idiom.
- [`docs/dispatcher.md`](dispatcher.md): batching, cascade bounds, and `$delay` continuations built on top of the task boundary.
