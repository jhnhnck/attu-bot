# reminders

scheduled reminder feature.

## nova_core.reminders.documents

`apps/bot/nova_core/reminders/documents.py`

nova_core.reminders.documents | MongoDB document model for reminder records.

### `ReminderDocument`

MongoDB document for a scheduled in-universe date reminder.

## nova_core.reminders.repositories

`apps/bot/nova_core/reminders/repositories.py`

nova_core.reminders.repositories | reminder repository class.

### `ReminderRepository`

repository for scheduled in-universe date reminders.

#### `ReminderRepository.get_by_prefix`

```python
async ReminderRepository.get_by_prefix(self, prefix: str, guild_id: int, user_id: int) -> ReminderDocument | None
```

fetch a reminder by id prefix (first 8 chars), scoped to guild + user.

#### `ReminderRepository.update_message_id`

```python
async ReminderRepository.update_message_id(self, reminder_id: str, message_id: int) -> None
```

store the bot response message id for jump URL construction.

#### `ReminderRepository.list_active_for_user`

```python
async ReminderRepository.list_active_for_user(self, guild_id: int, user_id: int) -> list[ReminderDocument]
```

return all unfired reminders for a user in a guild, sorted by target date.

#### `ReminderRepository.list_all_unfired`

```python
async ReminderRepository.list_all_unfired(self) -> list[ReminderDocument]
```

return all unfired reminders across all guilds.

#### `ReminderRepository.delete`

```python
async ReminderRepository.delete(self, reminder_id: str) -> bool
```

delete a reminder; returns True if a document was deleted.

## nova_core.reminders.task

`apps/bot/nova_core/reminders/task.py`

nova_core.reminders.task | reminder task.

#### `format_attu_date`

```python
format_attu_date(reminder: ReminderDocument) -> str
```

format a reminder's target date as a human-readable haracalnde date string.

#### `compute_fire_time`

```python
async compute_fire_time(reminder: ReminderDocument) -> datetime | None
```

convert a reminder's haracalnde date to a real-world datetime.

returns None if the fire time cannot be computed (paused or unauthorized guild).

### `ReminderTask`

wakes up at the exact time of the next pending reminder and delivers it.

uses dynamic scheduling via next_run() - sleeps until the earliest fire time
across all unfired reminders rather than polling on a fixed interval.

#### `ReminderTask.next_run`

```python
async ReminderTask.next_run(self) -> datetime | None
```

return the earliest real-world fire time across all unfired reminders.

#### `ReminderTask.run`

```python
async ReminderTask.run(self) -> None
```

fire any overdue reminders.
