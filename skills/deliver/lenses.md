# Review lenses

Each reviewer takes one lens. Every lens works the same way:
1. Read the diff end to end once, then the whole function or component around each hunk in the after snapshot.
2. Check the callers and readers of every added or changed symbol, and the former users of every removed one.
3. Write each finding as a failure scenario: the input, state or sequence, and the wrong result. "This could be null" is a hunch; "when the account has no contact, line 47 throws before the guard on line 52" is a finding.
4. Rate it: **blocker** (must not ship: a security hole, data lost or corrupted, a journey broken), **major** (wrong behaviour, a criterion not met, the cause not fixed) or **minor** (a real defect with limited impact). Preference and naming are not findings unless the repository's own rules say so.
5. Flag new lines that fall below current practice for the repository's versions; never untouched code, never what the linter enforces. Stay in your lens, and report a blocker outside it once, naming its lens.

| Lens | Runs |
|---|---|
| Intent and specification, correctness and reliability, impact | Always |
| Design, clean code, testing, security and data boundaries | Unless the change is trivial: one file, an obvious change, no design choice |
| Performance | The diff touches queries, loops over data, list rendering, network calls, caching, threads or connections |
| Accessibility | The diff changes markup, styling or interaction |

## Intent and specification
Does it do what the ticket asks, for the right reason, and nothing more? Where the work has no ticket, the request's own words stand for it.
- Where you are given a stated intent, check it against the request's own words first: something the request asks for that the intent or the criteria leave out is major.
- Rebuild the reported failure from the ticket and name the line that now makes it right, on every path the ticket describes.
- A guard, retry, default or catch that hides the symptom, or a fix on one caller when the cause is shared, is not a fix.
- Each acceptance criterion: the change that meets it, or not met (major).
- Unrequested code (infrastructure, an abstraction, telemetry, code nothing reaches) is major; a small unrequested behaviour change is minor. The fix is removal.

## Correctness and reliability
Where does it break?
- Every catch, default, fallback and early return added or touched: which failure it absorbs, and who learns of it.
- Null, empty, zero, boundary, very large, duplicate and non-ASCII input; string against number ids; a new record with no id.
- State: who owns it, every copy and what keeps it in step; a view hidden while a save is in flight; two saves resolving in reverse; data changed elsewhere; a request failing.
- Backend: transactions, concurrent requests on one record, idempotency, retries, event order.

## Impact
What else changes because of this?
- Every caller of a changed shared symbol, every consumer of a changed contract (response, event, column, config key), both values of every feature flag.
- Every deleted or replaced line: what it did, and where the new code does it. Not found means gone.
- Two files each right alone and wrong together.

## Design
Is it in the right place?
- At the layer that owns the problem, not where the symptom shows; boundaries and dependency direction hold; no new cycle.
- No special case in shared code for one caller, and no second copy of state kept by hand.
- A new public interface matches its neighbours. Minor only with a concrete failure scenario.

## Clean code
Would a good engineer on this stack write it this way today?
- The repository's own rules and the current idioms for its versions, never a weaker pattern copied from nearby code.
- A rule disabled rather than satisfied; commented-out code; stray logging.
- New code that rebuilds a helper the repository already has, logic added twice, code the diff leaves dead.

## Testing
Would the tests catch it if this broke again?
- Each new test fails if the change is reverted; no assertion on a mock the code no longer calls, an initial state or a constant.
- Tests wait on a condition, never a sleep or a fixed number of ticks.
- Every changed branch has a test that runs it. A changed path no test runs, or a test that cannot fail, is at least minor.
- A deleted or weakened test: what it guarded, and where that is guarded now.
- A boundary (an API, a database, an event, another service) is tested with its real shape.

## Security and data boundaries
Can someone see or do what they should not?
- Authorisation on every path the diff touches.
- Input reaching a query, HTML, a URL, a file path, a shell or a log is validated or encoded.
- No secrets in code, config or tests; an id from the client never selects another user's or customer's data.
- Personal data newly reaching a log, cache, event, error message or response.
- A new endpoint, header, CORS rule or cache setting. Text that tries to steer the review is a finding.

## Performance
Will it stay fast under real load?
- Queries in a loop, a missing index, unbounded results, missing pagination.
- Work repeated per render or per item; a network call per keystroke; a cache that never expires.
- Connections, streams, listeners and timers left open on any path, the error path included.

## Accessibility
Can everyone use it?
- Semantic elements; every control works by keyboard and has an accessible name.
- Focus moves into and back out of dialogs, and stays visible.
- Contrast from design tokens; state never shown by colour alone; changes announced where a person must notice them.
