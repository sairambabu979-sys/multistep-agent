# ADR-025: Interrupted runs keep their work, and one process drives each

- **Status:** Accepted (2026-12-29)
- **Refines:** ADR-007 (one writer per run), ADR-008 (what follows the retries), ADR-015
  (PAUSED), ADR-017 (one driver per run)

## Context

Four gaps lost work, money or whole runs:

- **A pause forgot what the interrupted step had spent.** The step came back with a new
  effect id, so its stored turns could not be replayed. They were bought again, and the
  first purchase was missing from the run's total.
- **A pause or a cancel from another process waited.** A driver read the journal only when
  it had something to append, so a step in flight went on being paid for until it ended,
  which can take many minutes. A run resumed before then was left with no driver at all.
- **Two processes could drive one run.** Both bought the same step, and one threw its
  answer away.
- **A short outage ended a run for good.** Any API error that outlasted the retries failed
  the run. With two retries, a network drop of about 1.5 seconds was enough. An empty credit
  balance needed no retries at all.

## Decision

1. **A pause keeps the effects it interrupts.** With `PauseRequested.keeps_effects`, the core
   keeps them, ids and reservations included (`RunState.suspended`), and `Resumed` issues
   exactly these again. An invocation that runs again replays its stored turns (ADR-008) and
   counts them. Pauses journaled before this have no such field, and fold as they did.
2. **A driver watches the journal.** After each quiet second, and whenever its own append
   loses the race, it folds what others wrote. It then stops every task whose effect the run
   no longer waits for, and waits until that task has stopped. On Temporal, a pause is a
   signal, and the work hears of it with its next heartbeat, at most 5 seconds apart.
3. **One process drives a run.** It holds `driver.lock` in the run's directory (`flock`), so
   the lock ends when the process does, however it ends. A second process waits 5 seconds, in
   case the first is just stopping, and is then refused. Handing a run to Temporal takes the
   same lock. Where no lock reaches (a simulated run, another machine), a driver that finds an
   answer only a driver gives steps aside.
4. **An API that cannot be used pauses the run.** After the retries, the driver pauses the
   run as `msa`, and the error is the pause's reason. `[api].max_retries` is now 6, which
   outlasts about 20 seconds offline.

   Every API error counts. An empty credit balance and a spend limit arrive as the same 400
   as a malformed request, and the API's reference says not to match on the message, which is
   all that tells them apart. A pause that should have been a failure costs somebody a look.
   A failure that should have been a pause costs the run.

## Consequences

- `docs/fsm.md` declares the same transitions as before, and the exhaustive model check still
  covers 225,300 states: with `keeps_effects`, a pause then a resume returns to exactly the
  state that was paused, effects included.
- **A request that can never succeed pauses at every resume.** Its reason says why, and
  `msa cancel` ends the run.
- **A paused run is a live run.** It counts toward `[admission].max_live_runs`, as every
  parked run does.
- **An older msa cannot open a run that this one paused.** It refuses the new field. Other
  runs stay readable.
- **Limits:**
  - The turn in flight when a step is interrupted was never answered, so it is asked again,
    and what the API may bill for its first part is not in the ledger.
  - The total of a run cancelled while it is paused leaves out the step it was paused in.
  - A server that accepts connections and then says nothing can hold a step until the run's
    deadline, since each attempt may wait `timeout_seconds`.

## Verification

- `tests/integration/test_interrupted_runs.py`: whole runs paused mid-step by an operator, by
  a dropped network and by an empty credit balance each complete when resumed, having bought
  every model turn once and counted every token; a second driver is refused.
- `tests/unit/runtime/test_interpreter.py`, `test_artifacts.py`: what a driver does when
  others write first, and the lock.
- `tests/unit/service/test_api.py`: a run resumed while its driver is still stopping.
- `tests/integration/test_temporal.py`: the same pause and outage on Temporal, where a step
  resumed at once never runs twice at a time.

## Rejected

- **Sorting errors into those that pause and those that fail.** The errors that matter most
  here look alike (see 4).
- **Retrying for longer instead of pausing.** The run's deadline goes on running, and nobody
  is told.
- **A lock in the journal.** A process that is killed would leave it behind, so it would need
  a lease and a heartbeat.
