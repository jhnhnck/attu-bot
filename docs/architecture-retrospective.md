# architecture retrospective

if we started AttuBot over, we'd keep the monorepo and build a modular monolith around feature services. a slash command, a scheduled task, and an admin request should all be able to advance a year through the same operation. the calendar should work without starting a Discord client.

the [architecture reference](architecture.md) describes the current system. the changes below are proposals, except for the decision to retire legacy starboard in favor of CCBoard. the cutover procedure is still open.

## lessons for a rebuild

### 1. construct dependencies explicitly

importing `nova_core.client.core` gives callers the bot, configuration, and database together. even a migration can pull in the Discord client through repository setup. each executable should construct its own dependencies at startup and pass each service only what it uses. a migration should need storage and settings alone.

### 2. put business rules in feature services

`/time advance` calls a private method on `NovaYearTask`. that makes the scheduler the owner of an operation an administrator can also initiate. give the calendar a public interface for advancing, pausing, resuming, and changing year length. callers handle permissions and presentation. the service owns the transition rules, including which checks a forced advance can bypass.

### 3. give guild settings one schema

the [configuration system](config-system.md) separates deployment settings from guild settings. keep those tiers. share typed nested guild settings across admin validation, storage, and runtime loading so a field cannot silently disappear between them.

| kind of data | examples | owner |
|---|---|---|
| operator settings | year length, announcement channel | settings service |
| calendar state | current year, epoch anchor, pause state | calendar service |
| runtime state | cached guild name, connected clients | running process |

changing year length can also move the epoch. the calendar service should coordinate both changes and preserve the timeline.

### 4. make interrupted operations resumable

year rollover creates the year before posting markers, renaming the voice channel, editing the wiki, and sending the announcement. if the fourth marker fails, the next scheduled check can see an existing year while the guild still has only three markers.

record progress by guild, year, step, and destination. save returned message IDs. if a request times out after Discord may have accepted it, check what was published before retrying. resume unfinished steps without advancing the year again. use the same approach for reminders and repair jobs where duplicate delivery matters.

### 5. choose storage around consistency requirements

FerretDB compatibility has constrained transactions, bulk writes, and indexing. for a fresh build, evaluate native PostgreSQL against operations such as transferring ownership of an egg and keeping years, markers, and guilds consistent. relational constraints would be useful there.

for the existing project, pursue the planned native MongoDB cutover and verify the required guarantees on the target deployment. keep schema migrations in a separate executable that finishes before either database consumer starts.

### 6. organize code by feature

following a calendar change currently means tracing commands, client models, scheduled tasks, and repositories. keep a feature's rules, models, repository interface, and public operations together. use the existing feature manifests for registration. other features should call the public operations instead of editing the feature's records directly.

### 7. retire legacy starboard in favor of CCBoard

maintaining two board implementations leaves fixes unevenly distributed. CCBoard already handles multi-image galleries and media cases that remain in the legacy backlog. make [CCBoard](features/ccboard.md) the sole implementation and keep `/stars` as the proposed user-facing interface.

the existing converter copies entries and weighted reactions and preserves board message IDs. it has no operator entry point yet. before retirement, settle these migration questions.

- how will operators preview skipped emoji, missing snapshots, and score changes?
- how will reactions added or removed during conversion reach the final board?
- how will we verify that existing posts and links survive without duplicate publication?
- how will rollback preserve reactions received after CCBoard takes over?
- which rendering helpers must move out of legacy code before deletion?

### 8. separate startup from reconnects

`/ping` needs registration before the first command sync. persistent views need restoration, and background tasks need initialized dependencies. make those prerequisites explicit in startup order. report gateway connectivity and application readiness separately. on reconnect, refresh only the resources that lost their connection.

### 9. give each mutation one owner

the admin API can save a guild setting before the bot reloads it. if reload fails, the stored and active values diverge. give the settings service responsibility for validation and persistence. record a revision on save, track the revision each consumer applied, and retry missed reloads. let operators distinguish a saved change from an active one.

### 10. test rules separately from framework wiring

exercise calendar rules with controlled time and a small repository substitute. use database component tests for persistence and concurrency. keep focused offline tests for real extension registration, predicates, startup ordering, and view restoration. direct callback tests bypass checks that Discord normally invokes.

## first pilot

extract the calendar service behind the existing manual and scheduled entry points. keep the current commands and responses. the pilot succeeds when these scenarios pass offline.

- a paused guild skips scheduled rollover while an authorized forced advance follows its own rules
- concurrent requests for the same guild and target year create one transition
- a restart after three of four markers resumes the fourth and the remaining work
- an uncertain send outcome triggers reconciliation before another announcement goes out

use the pilot to decide which recovery and dependency patterns are worth sharing with reminders, board publication, and administrative jobs.
