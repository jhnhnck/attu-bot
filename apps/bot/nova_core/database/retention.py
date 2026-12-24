# SPDX-License-Identifier: Apache-2.0
"""nova_core.database.retention | inventory and expire guild-scoped history and moderation receipts."""

from collections.abc import AsyncIterator

from pymongo.asynchronous.database import AsyncDatabase

from attu_models.repositories import MessageRepository


class RetentionRepository:
    def __init__(self, database: AsyncDatabase):
        from nova_core.ccboard.repositories import EntryRepository, ReactionRepository

        self.messages = database[MessageRepository.COLLECTION]
        self.entries = database[EntryRepository.COLLECTION]
        self.votes = database[ReactionRepository.COLLECTION]
        self.logs = database['moderation_receipts']
        self.suppressed = database['purged_board_sources']

    async def record_log(self, guild_id: int, channel_id: int, message_id: int, author_id: int, created_at: int) -> None:
        row = {'guild_id': guild_id, 'channel_id': channel_id, 'message_id': message_id, 'author_id': author_id, 'created_at': created_at}
        await self.logs.update_one({'_id': str(message_id)}, {'$set': row}, upsert=True)

    async def due_logs(self, guild_id: int, channel_id: int, before: int) -> AsyncIterator[dict]:
        query = {'guild_id': guild_id, 'channel_id': channel_id, 'created_at': {'$gt': 0, '$lt': before}}
        async for row in self.logs.find(query):
            yield row

    async def forget_log(self, row: dict) -> None:
        await self.logs.delete_one({'_id': row['_id'], 'guild_id': row['guild_id'], 'channel_id': row['channel_id']})

    async def blocked(self, guild_id: int, message_id: int) -> bool:
        return await self.suppressed.find_one({'_id': str(message_id), 'guild_id': guild_id}) is not None

    async def forget_source(self, guild_id: int, message_id: int) -> None:
        key = {'guild_id': guild_id, 'message_id': message_id}
        # ordinary deletions must not create a permanent message index
        if await self.entries.find_one(key, {'_id': 1}):
            await self.suppressed.update_one({'_id': str(message_id)}, {'$set': {'guild_id': guild_id}}, upsert=True)
        await self.entries.delete_many(key)
        await self.entries.update_many({'guild_id': guild_id, 'reply_snapshot.message_id': message_id}, {'$set': {'reply_snapshot': None}})
        await self.votes.delete_many(key)

    async def candidates(self, guild_id: int, before: int) -> AsyncIterator[tuple[int, bool]]:
        query = {'guild_id': guild_id, 'created_at': {'$gt': 0, '$lt': before}}
        async for row in self.messages.find(query, {'message_id': 1, 'deleted': 1}):
            yield row['message_id'], bool(row.get('deleted'))

    async def board_sources(self, guild_id: int) -> AsyncIterator[dict]:
        projection = {'message_id': 1, 'starboard_message_id': 1, 'snapshot.created_at': 1}
        async for row in self.entries.find({'guild_id': guild_id}, projection):
            yield row

    async def expire_message(self, guild_id: int, message_id: int, before: int) -> None:
        await self.messages.delete_many({'guild_id': guild_id, 'message_id': message_id, 'created_at': {'$gt': 0, '$lt': before}})

    async def featured(self, guild_id: int, message_id: int) -> bool:
        row = await self.entries.find_one({'guild_id': guild_id, 'message_id': message_id}, {'starboard_message_id': 1})
        return bool(row and row.get('starboard_message_id'))

    async def expire_unposted(self, guild_id: int, message_id: int, before: int) -> None:
        key = {'guild_id': guild_id, 'message_id': message_id}
        result = await self.entries.delete_one({**key, 'starboard_message_id': None, 'snapshot.created_at': {'$gt': 0, '$lt': before}})
        if result.deleted_count:
            await self.votes.delete_many(key)
