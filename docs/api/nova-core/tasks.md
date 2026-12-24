# tasks

background task base class and built-in task implementations.

## nova_core.tasks.base

`apps/bot/nova_core/tasks/base.py`

nova_core.tasks.base | base task class.

### `BaseTask`

abstract base for all recurring tasks.

three scheduling modes:
  - fixed interval: set `interval`; `next_run()` is unused
  - dynamic schedule: override `next_run()` to return the exact datetime for the next
    execution; `interval` should be set to None
  - run once: set `run_once = True`; `run()` is called on the first tick, then the
    task stops; `on_stop()` is called automatically after `run()` completes

the scheduler calls `on_start()` once before entering the run loop, then either
sleeps for `interval` or sleeps until the datetime returned by `next_run()` before
each `run()` call. if `run_immediately` is True, `run()` is also called once right
after `on_start()` before the first sleep.

`on_stop()` is called once after the loop exits.

#### `BaseTask.request_wake`

```python
BaseTask.request_wake(self) -> None
```

interrupt a dynamic sleep so next_run() is re-evaluated immediately.

#### `BaseTask.run`

```python
async BaseTask.run(self) -> None
```

single execution body - called once per schedule tick.

#### `BaseTask.next_run`

```python
async BaseTask.next_run(self) -> datetime | None
```

return the datetime for the next execution.

override this for dynamic scheduling. return None to fall back to `interval`.
only consulted when `interval` is None or when this method is overridden.

#### `BaseTask.on_start`

```python
async BaseTask.on_start(self) -> None
```

called once before the first run. use to await dependencies.

#### `BaseTask.on_stop`

```python
async BaseTask.on_stop(self) -> None
```

called once after the loop exits. use for cleanup.

## nova_core.tasks.scheduler

`apps/bot/nova_core/tasks/scheduler.py`

nova_core.tasks.scheduler | task scheduler.

### `TaskScheduler`

async task scheduler.

provides:
- add_job(coro, name): fire-and-forget background tasks
- register(task): recurring tasks that run in a loop
- start_all(): begin all registered recurring tasks
- stop_all(): gracefully stop all tasks

#### `TaskScheduler.add_job`

```python
TaskScheduler.add_job(self, coro: Coroutine, kind: str, *parts: object) -> None
```

add a fire-and-forget background task.

args:
    coro: coroutine to run
    kind: CamelCase task kind (e.g. 'Job', 'HatchAnimation', 'PresenceUpdate')
    *parts: optional context values joined with ':' inside brackets
            e.g. add_job(coro, 'Job', 'fix_messages', '#general')
            produces name 'Job[fix_messages:#general]'

#### `TaskScheduler.register`

```python
TaskScheduler.register(self, task: BaseTask) -> None
```

register a recurring task (BaseTask subclass).

#### `TaskScheduler.registered_tasks`

```python
TaskScheduler.registered_tasks(self) -> list[BaseTask]
```

return the currently registered task instances (for idempotence checks).

#### `TaskScheduler.start_all`

```python
async TaskScheduler.start_all(self) -> None
```

start all registered recurring tasks.

#### `TaskScheduler.stop_all`

```python
async TaskScheduler.stop_all(self) -> None
```

gracefully stop all tasks and wait for completion.

## nova_core.tasks.db_backup

`apps/bot/nova_core/tasks/db_backup.py`

nova_core.tasks.db_backup | database backup task.

### `DatabaseBackupTask`

daily task that runs mongodump and writes a full database backup to disk.

disabled (no-op) when config.backup.path is empty or mongodump is not found.

## nova_core.tasks.egg_cleanup

`apps/bot/nova_core/tasks/egg_cleanup.py`

nova_core.tasks.egg_cleanup | egg thread cleanup task.

### `EggCleanupTask`

periodic task that deletes non-egg messages from egg threads.

runs on a configurable interval (default 6 hours). for each user's egg
thread, deletes any message older than the cleanup cutoff whose id is not
tracked in the egg database.

## nova_core.tasks.error_hook

`apps/bot/nova_core/tasks/error_hook.py`

nova_core.tasks.error_hook | error hook task.

### `ErrorHookTask`

ensures the error webhook exists and refreshes it if needed.

runs once at startup (via run_immediately) and then hourly to ensure the webhook is valid.

#### `ErrorHookTask.run`

```python
async ErrorHookTask.run(self) -> None
```

ensure error webhook exists.

## nova_core.tasks.logo_update

`apps/bot/nova_core/tasks/logo_update.py`

nova_core.tasks.logo_update | logo update task.

### `LogoUpdateTask`

recurring task to keep the logo in sync with theme settings.

runs on a fixed 10-minute interval. color is derived from HSL values stored in theme config.

#### `LogoUpdateTask.run`

```python
async LogoUpdateTask.run(self) -> None
```

update the bot and guild icons based on theme rotation.

## nova_core.tasks.message_backfill

`apps/bot/nova_core/tasks/message_backfill.py`

nova_core.tasks.message_backfill | message backfill task.

### `MessageBackfillTask`

one-shot task that runs at startup to backfill messages missed while the bot was offline.

for each text channel in authorized guilds (excluding the logs channel), queries the
latest stored message_id and fetches anything newer from the Discord API. runs once
immediately on start, then idles indefinitely.

#### `MessageBackfillTask.run`

```python
async MessageBackfillTask.run(self) -> None
```

backfill all text channels and active threads across all valid guilds.

## nova_core.tasks.nova_year

`apps/bot/nova_core/tasks/nova_year.py`

nova_core.tasks.nova_year | guild year rollover task.

### `NovaYearTask`

wakes up at the exact time of the next guild rollover and advances the year.

uses dynamic scheduling via next_run() - sleeps until the earliest rollover
time across all valid guilds rather than polling on a fixed interval.

#### `NovaYearTask.next_run`

```python
async NovaYearTask.next_run(self) -> datetime | None
```

return the earliest upcoming rollover time across all valid guilds.

#### `NovaYearTask.run`

```python
async NovaYearTask.run(self) -> None
```

check all guilds for year rollover eligibility.

## nova_core.tasks.presence

`apps/bot/nova_core/tasks/presence.py`

nova_core.tasks.presence | presence update task: keeps bot status in sync with egg hatch count.

### `PresenceUpdateTask`

updates bot presence to reflect the total hatched egg count.

triggered immediately on each egg hatch via scheduler.add_job() and runs
on a 30-minute fallback schedule.

## nova_core.tasks.reload_watcher

Retired. The signed bridge now handles config reloads.
