# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.repositories | MongoDB repository classes for the ccboard feature."""

from collections import Counter
from collections.abc import Callable

from pymongo import ASCENDING, DESCENDING
from pymongo.asynchronous.database import AsyncDatabase

from nova_core.ccboard.documents import BoardEntryDocument, DisplayLocation, ReactionDocument, credited_author
from nova_core.config import GuildCCBoard


# a recent board post can reference a much older original
_BOARD_ORDER = [('starboard_message_id', DESCENDING), ('message_id', ASCENDING)]


def leaderboard_recipients(cfg: GuildCCBoard, author_id: int, *, is_bot: bool, effective_author_id: int | None) -> set[int]:
    """share received credit once per person without changing the stored attribution."""
    recipient = credited_author(author_id, is_bot=is_bot, effective_author_id=effective_author_id)
    people = {cfg.primary_account(recipient)} if recipient is not None else set()
    if is_bot and str(author_id) in cfg.shared_credit_bots:
        people.add(cfg.primary_account(author_id))
    return people


class ReactionRepository:
    """repository for ccboard reaction documents (one per message_id, user_id).

    records are never hard-deleted; on remove, `removed` is set to True. on re-react with
    the same emoji, the existing doc is refreshed in place. on re-react with a different
    emoji, the existing doc is soft-deleted and a new one is created.
    """

    COLLECTION = 'ccboard_reactions'

    def __init__(self, db: AsyncDatabase):
        self.db = db

    async def has_guild_data(self, guild_id: int) -> bool:
        return await self.db[self.COLLECTION].find_one({'guild_id': guild_id}, {'_id': 1}) is not None

    async def init_indexes(self):
        # natural primary key; one vote per (message, user) at the db level
        await self.db[self.COLLECTION].create_index([('message_id', ASCENDING), ('user_id', ASCENDING)], unique=True)
        await self.db[self.COLLECTION].create_index('guild_id')
        await self.db[self.COLLECTION].create_index('author_id')
        await self.db[self.COLLECTION].create_index('user_id')
        await self.db[self.COLLECTION].create_index([('message_id', ASCENDING), ('removed', ASCENDING)])

    async def get_active(self, message_id: int, user_id: int) -> ReactionDocument | None:
        """return the active (`removed=False`) reaction for this user on this message, if any."""
        doc = await self.db[self.COLLECTION].find_one({'message_id': message_id, 'user_id': user_id, 'removed': False})
        if doc:
            doc.pop('_id', None)
            return ReactionDocument(**doc)
        return None

    async def upsert_active(self, doc: ReactionDocument) -> None:
        """upsert a reaction doc as active. caller is responsible for soft-deleting any prior
        different-emoji record before calling this (one-vote enforcement step 8)."""
        data = doc.model_dump()
        data['removed'] = False
        data['removed_at'] = None
        await self.db[self.COLLECTION].update_one(
            {'message_id': doc.message_id, 'user_id': doc.user_id},
            {'$set': data},
            upsert=True,
        )

    async def soft_delete(self, message_id: int, user_id: int, *, expected_emoji: str | None = None, now: int) -> ReactionDocument | None:
        """soft-delete the active reaction for (message_id, user_id).

        if `expected_emoji` is provided and the active doc's emoji does not match, returns
        None without modifying anything (this is the stale-echo case from spec step 8).
        returns the soft-deleted doc on success, or None if no active doc exists.
        """
        from pymongo import ReturnDocument

        match: dict = {'message_id': message_id, 'user_id': user_id, 'removed': False}
        if expected_emoji is not None:
            match['emoji_str'] = expected_emoji
        result = await self.db[self.COLLECTION].find_one_and_update(
            match,
            {'$set': {'removed': True, 'removed_at': now}},
            return_document=ReturnDocument.AFTER,
        )
        if result is None:
            return None
        result.pop('_id', None)
        return ReactionDocument(**result)

    async def soft_delete_all_for_message(self, message_id: int, *, now: int, guild_id: int | None = None, source_message_id: int | None = None, emoji_str: str | None = None) -> int:
        """limit Discord clears to the physical source, leaving purge free to remove all votes."""
        match: dict = {'message_id': message_id, 'removed': False}
        if guild_id is not None:
            match['guild_id'] = guild_id
        if source_message_id is not None:
            match['source_message_id'] = source_message_id
        if emoji_str is not None:
            match['emoji_str'] = emoji_str
        result = await self.db[self.COLLECTION].update_many(match, {'$set': {'removed': True, 'removed_at': now}})
        return result.modified_count

    async def linked_points(self, entry: BoardEntryDocument, cfg: GuildCCBoard) -> tuple[int, int]:
        votes = await self.list_for_message(entry.message_id, include_removed=False)
        return cfg.vote_totals({vote.user_id: vote.point_value for vote in votes}, entry.effective_author_id or entry.author_id)

    async def guild_votes(self, guild_id: int) -> dict[int, dict[int, int]]:
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id, 'removed': False}, {'message_id': 1, 'user_id': 1, 'point_value': 1})
        votes = {}
        async for row in cursor:
            votes.setdefault(row['message_id'], {})[row['user_id']] = row['point_value']
        return votes

    async def aggregate_points(self, message_id: int) -> tuple[int, int]:
        """return (net_points, positive_points) for active reactions on this message."""
        pipeline = [
            {'$match': {'message_id': message_id, 'removed': False}},
            {
                '$group': {
                    '_id': None,
                    'net_points': {'$sum': '$point_value'},
                    'positive_points': {
                        '$sum': {'$cond': [{'$gt': ['$point_value', 0]}, '$point_value', 0]},
                    },
                }
            },
        ]
        cursor = await self.db[self.COLLECTION].aggregate(pipeline)
        docs = await cursor.to_list(length=1)
        if not docs:
            return 0, 0
        return int(docs[0].get('net_points', 0)), int(docs[0].get('positive_points', 0))

    async def list_for_message(self, message_id: int, *, include_removed: bool = True) -> list[ReactionDocument]:
        """return all reactions on a message; for /debug ccboard show_reactions."""
        match: dict = {'message_id': message_id}
        if not include_removed:
            match['removed'] = False
        cursor = self.db[self.COLLECTION].find(match)
        docs = await cursor.to_list(length=None)
        return [ReactionDocument(**{k: v for k, v in doc.items() if k != '_id'}) for doc in docs]

    async def message_ids_with_emoji(self, guild_id: int, emoji_str: str) -> list[int]:
        """return distinct message_ids in this guild that have an active reaction with this emoji."""
        pipeline = [
            {'$match': {'guild_id': guild_id, 'emoji_str': emoji_str, 'removed': False}},
            {'$group': {'_id': '$message_id'}},
        ]
        cursor = await self.db[self.COLLECTION].aggregate(pipeline)
        return [doc['_id'] for doc in await cursor.to_list(length=None)]

    async def leaderboard_most_given(self, guild_id: int, limit: int = 10, *, cfg: GuildCCBoard | None = None) -> list[dict]:
        """top users by count of active positive-point reactions given."""
        if cfg and cfg.account_links:
            votes = await self.guild_votes(guild_id)
            counts = Counter()
            for row in await EntryRepository(self.db).score_rows(guild_id):
                counted = cfg.counted_votes(votes.get(row['message_id'], {}), row.get('effective_author_id') or row['author_id'])
                counts.update(person for person, points in counted.items() if points > 0)
            return [{'_id': person, 'total_given': total} for person, total in counts.most_common(limit)]
        pipeline = [
            {'$match': {'guild_id': guild_id, 'removed': False, 'point_value': {'$gt': 0}}},
            {'$group': {'_id': '$user_id', 'total_given': {'$sum': 1}}},
            {'$sort': {'total_given': -1}},
            {'$limit': limit},
        ]
        cursor = await self.db[self.COLLECTION].aggregate(pipeline)
        return await cursor.to_list(length=limit)


class EntryRepository:
    """repository for ccboard entry documents (one per tracked message)."""

    COLLECTION = 'ccboard_entries'

    def __init__(self, db: AsyncDatabase):
        self.db = db

    async def has_guild_data(self, guild_id: int) -> bool:
        return await self.db[self.COLLECTION].find_one({'guild_id': guild_id}, {'_id': 1}) is not None

    async def init_indexes(self):
        await self.db[self.COLLECTION].create_index('message_id', unique=True)
        await self.db[self.COLLECTION].create_index('guild_id')
        await self.db[self.COLLECTION].create_index('author_id')
        await self.db[self.COLLECTION].create_index('effective_author_id')
        await self.db[self.COLLECTION].create_index('starboard_message_id')
        # multikey index for redirect lookups from /stars command response messages
        await self.db[self.COLLECTION].create_index('display_message_ids')
        await self.db[self.COLLECTION].create_index('positive_points')
        await self.db[self.COLLECTION].create_index('last_reaction_at')
        # is_dirty + last_reaction_at compound supports the manager's settled-entries query
        await self.db[self.COLLECTION].create_index([('is_dirty', ASCENDING), ('last_reaction_at', ASCENDING)])

    async def get(self, message_id: int) -> BoardEntryDocument | None:
        doc = await self.db[self.COLLECTION].find_one({'message_id': message_id})
        if doc:
            doc.pop('_id', None)
            return BoardEntryDocument(**doc)
        return None

    async def conflicting_sources(self, original_id: int, source_ids: list[int]) -> set[int]:
        """find sources also claimed by a different original, including nested entries."""
        fields = ('message_id', 'starboard_message_id', 'display_message_ids')
        query = {'$or': [{key: {'$in': source_ids}} for key in fields]}
        conflicts = set()
        wanted = set(source_ids)
        async for row in self.db[self.COLLECTION].find(query, dict.fromkeys(fields, 1)):
            if row['message_id'] != original_id:
                conflicts.update(wanted.intersection((row['message_id'], row.get('starboard_message_id'), *row.get('display_message_ids', []))))
        return conflicts

    async def get_by_starboard_message(self, starboard_message_id: int) -> BoardEntryDocument | None:
        doc = await self.db[self.COLLECTION].find_one({'starboard_message_id': starboard_message_id})
        if doc:
            doc.pop('_id', None)
            return BoardEntryDocument(**doc)
        return None

    async def get_by_display_message(self, display_message_id: int) -> BoardEntryDocument | None:
        """find an entry whose display_message_ids array contains this id."""
        doc = await self.db[self.COLLECTION].find_one({'display_message_ids': display_message_id})
        if doc:
            doc.pop('_id', None)
            return BoardEntryDocument(**doc)
        return None

    async def upsert(self, doc: BoardEntryDocument) -> None:
        data = doc.model_dump()
        await self.db[self.COLLECTION].update_one(
            {'message_id': doc.message_id},
            {'$set': data},
            upsert=True,
        )

    async def set_starboard_message(self, message_id: int, starboard_message_id: int | None) -> None:
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {'$set': {'starboard_message_id': starboard_message_id}},
        )

    async def set_reply_created(self, message_id: int) -> None:
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {'$set': {'reply_created': True}},
        )

    async def append_display_message_id(self, message_id: int, display_message_id: int, *, channel_id: int, cap: int = 20) -> None:
        """keep the redirect index and its channel evidence bounded in one write."""
        location = DisplayLocation(message_id=display_message_id, channel_id=channel_id)
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {
                '$push': {
                    'display_message_ids': {'$each': [display_message_id], '$slice': -cap},
                    'display_locations': {'$each': [location.model_dump()], '$slice': -cap},
                },
            },
        )

    async def score_rows(self, guild_id: int, *, linked_only: bool = False) -> list[dict]:
        match = {'guild_id': guild_id}
        if linked_only:
            match['linked_score'] = True
        fields = ('message_id', 'author_id', 'effective_author_id', 'net_points', 'positive_points')
        return await self.db[self.COLLECTION].find(match, dict.fromkeys(fields, 1)).to_list(length=None)

    async def set_points(self, message_id: int, *, net_points: int, positive_points: int, linked_score: bool = False, queue_edit: bool = False) -> None:
        values = {'net_points': net_points, 'positive_points': positive_points, 'linked_score': linked_score}
        if queue_edit:
            values['is_dirty'] = True
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {'$set': values},
        )

    async def mark_dirty(self, message_id: int, *, last_reaction_at: int) -> None:
        """called by the watcher on every reaction event; flags the entry for manager pickup."""
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {'$set': {'is_dirty': True, 'last_reaction_at': last_reaction_at}},
        )

    async def mark_synced(self, message_id: int, *, now: int) -> None:
        """called by the manager after a successful sync."""
        await self.db[self.COLLECTION].update_one(
            {'message_id': message_id},
            {'$set': {'is_dirty': False, 'last_synced_at': now}},
        )

    async def mark_all_dirty(self, guild_id: int) -> int:
        """force the manager to rebuild every post in this guild on the next tick (/fix ccboard regen)."""
        result = await self.db[self.COLLECTION].update_many(
            {'guild_id': guild_id},
            {'$set': {'is_dirty': True}},
        )
        return result.modified_count

    async def find_settled(
        self,
        guild_id: int,
        *,
        now: int,
        debounce_seconds: int = 60,
        limit: int = 50,
        eligible: Callable[[BoardEntryDocument], bool] | None = None,
        posted: bool | None = None,
        prioritize: Callable[[BoardEntryDocument], bool] | None = None,
    ) -> list[BoardEntryDocument]:
        """pick eligible edits newest first, then unlinked originals oldest first."""
        if limit <= 0:
            return []
        query = {
            'guild_id': guild_id,
            'is_dirty': True,
            'last_reaction_at': {'$lte': now - debounce_seconds},
        }
        if posted is not None:
            query['starboard_message_id'] = {'$ne': None} if posted else None
        # a full page of inaccessible snapshots must not block later entries
        batch = []
        deferred = []
        async with self.db[self.COLLECTION].find(query).sort(_BOARD_ORDER).batch_size(limit) as cursor:
            async for doc in cursor:
                entry = BoardEntryDocument.model_validate(doc)
                if eligible is not None and not eligible(entry):
                    continue
                if prioritize is not None and not prioritize(entry):
                    if len(deferred) < limit:
                        deferred.append(entry)
                    continue
                batch.append(entry)
                if len(batch) == limit:
                    break
        return batch + deferred[: limit - len(batch)]

    async def backlog(self, guild_id: int, *, cutoff: int, eligible: Callable[[BoardEntryDocument], bool], qualifies: Callable[[BoardEntryDocument], bool]) -> dict[str, int]:
        """count both queues without changing entries or retrieving live messages."""
        collection = self.db[self.COLLECTION]
        total = await collection.count_documents({'guild_id': guild_id})
        counts = {'total': total, 'dirty': 0, 'waiting': 0, 'settled': 0, 'edits': 0, 'unposted': 0, 'blocked_edits': 0, 'blocked_unposted': 0, 'qualifying': 0, 'below_threshold': 0}
        async for doc in collection.find({'guild_id': guild_id, 'is_dirty': True}):
            counts['dirty'] += 1
            if doc.get('last_reaction_at', 0) > cutoff:
                counts['waiting'] += 1
                continue
            counts['settled'] += 1
            entry = BoardEntryDocument.model_validate(doc)
            queue = 'edits' if entry.starboard_message_id is not None else 'unposted'
            counts[queue] += 1
            if not eligible(entry):
                counts['blocked_' + queue] += 1
            elif queue == 'unposted':
                counts['qualifying' if qualifies(entry) else 'below_threshold'] += 1
        return counts

    async def get_random(
        self,
        guild_id: int,
        *,
        posted: bool = True,
        author_id: int | None = None,
        message_ids: list[int] | None = None,
    ) -> BoardEntryDocument | None:
        """sample by board link, optionally restricting to credited author or matching message IDs."""
        match: dict = {'guild_id': guild_id, 'starboard_message_id': {'$ne': None} if posted else None}
        if message_ids is not None:
            match['message_id'] = {'$in': message_ids}
        if author_id is not None:
            match['$or'] = [
                {'effective_author_id': author_id},
                {'effective_author_id': None, 'author_id': author_id, 'snapshot.author.bot': {'$ne': True}},
            ]
        pipeline = [{'$match': match}, {'$sample': {'size': 1}}]
        cursor = await self.db[self.COLLECTION].aggregate(pipeline)
        docs = await cursor.to_list(length=1)
        if docs:
            docs[0].pop('_id', None)
            return BoardEntryDocument(**docs[0])
        return None

    async def delete(self, message_id: int) -> bool:
        """delete an entry doc; returns True if a document was deleted."""
        result = await self.db[self.COLLECTION].delete_one({'message_id': message_id})
        return result.deleted_count > 0

    async def all_for_guild(self, guild_id: int) -> list[BoardEntryDocument]:
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id})
        docs = await cursor.to_list(length=None)
        return [BoardEntryDocument(**{k: v for k, v in doc.items() if k != '_id'}) for doc in docs]

    async def delete_duplicate(self, entry: BoardEntryDocument) -> bool:
        """remove the verified source row only if its ownership and post have not changed."""
        match = entry.model_dump(include={'guild_id', 'message_id', 'channel_id', 'author_id', 'starboard_message_id'})
        result = await self.db[self.COLLECTION].delete_one(match)
        return result.deleted_count == 1

    async def duplicate_audit_rows(self, guild_id: int) -> dict[int, dict]:
        """load only the links and attribution needed to match outputs against originals."""
        fields = ('message_id', 'channel_id', 'author_id', 'effective_author_id', 'starboard_message_id', 'display_message_ids', 'snapshot.content.text', 'snapshot.refs.starboard_post')
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id}, {'_id': 0, **dict.fromkeys(fields, 1)})
        return {row['message_id']: row async for row in cursor}

    async def distinct_channel_ids(self, guild_id: int) -> list[int]:
        """return distinct channel_ids of entries in this guild; used to scope recovery scans."""
        result = await self.db[self.COLLECTION].distinct('channel_id', {'guild_id': guild_id})
        return [int(v) for v in result]

    async def recent_authors(self, guild_id: int, *, limit: int) -> list[int | None]:
        """return recent credit recipients, retaining uncredited posts as streak breaks."""
        projection = {'author_id': 1, 'effective_author_id': 1, 'snapshot.author.bot': 1}
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id, 'starboard_message_id': {'$ne': None}}, projection=projection).sort('last_synced_at', -1).limit(limit)
        docs = await cursor.to_list(length=limit)
        return [credited_author(doc['author_id'], is_bot=doc.get('snapshot', {}).get('author', {}).get('bot', False), effective_author_id=doc.get('effective_author_id')) for doc in docs]

    async def _rank_recipients(self, match: dict, key: str, amount: str | int, limit: int, cfg: GuildCCBoard | None) -> list[dict]:
        if not cfg or not (cfg.account_links or cfg.shared_credit_bots):
            pipeline = [
                {'$match': {**match, '$or': [{'effective_author_id': {'$ne': None}}, {'snapshot.author.bot': {'$ne': True}}]}},
                {'$group': {'_id': {'$ifNull': ['$effective_author_id', '$author_id']}, key: {'$sum': amount}}},
                {'$sort': {key: -1}},
                {'$limit': limit},
            ]
            cursor = await self.db[self.COLLECTION].aggregate(pipeline)
            return await cursor.to_list(length=limit)

        # retain both identities until linked and shared recipients have been deduplicated
        attribution = {'author': '$author_id', 'recipient': '$effective_author_id', 'bot': '$snapshot.author.bot'}
        cursor = await self.db[self.COLLECTION].aggregate([{'$match': match}, {'$group': {'_id': attribution, key: {'$sum': amount}}}])
        totals = Counter()
        async for row in cursor:
            source = row['_id']
            for person in leaderboard_recipients(cfg, source['author'], is_bot=source.get('bot', False), effective_author_id=source.get('recipient')):
                totals[person] += row[key]
        return [{'_id': person, key: total} for person, total in totals.most_common(limit)]

    async def leaderboard_most_stars(self, guild_id: int, limit: int = 10, *, cfg: GuildCCBoard | None = None) -> list[dict]:
        """top credited users by net points received."""
        return await self._rank_recipients({'guild_id': guild_id}, 'total_stars', '$net_points', limit, cfg)

    async def leaderboard_most_starred(self, guild_id: int, limit: int = 10, *, cfg: GuildCCBoard | None = None) -> list[dict]:
        """top credited users by count of messages on the board."""
        match = {'guild_id': guild_id, 'starboard_message_id': {'$ne': None}}
        return await self._rank_recipients(match, 'starred_messages', 1, limit, cfg)

    async def leaderboard_top_messages(self, guild_id: int, limit: int = 10) -> list[BoardEntryDocument]:
        """top messages by net points."""
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id, 'starboard_message_id': {'$ne': None}}).sort('net_points', -1).limit(limit)
        docs = await cursor.to_list(length=limit)
        return [BoardEntryDocument(**{k: v for k, v in doc.items() if k != '_id'}) for doc in docs]

    async def linked_posts(self, guild_id: int) -> list[tuple[int, int]]:
        """snapshot original and post IDs in newest-first board order for a new edit pass."""
        cursor = self.db[self.COLLECTION].find({'guild_id': guild_id, 'starboard_message_id': {'$ne': None}}, {'message_id': 1, 'starboard_message_id': 1}).sort(_BOARD_ORDER)
        return [(row['message_id'], row['starboard_message_id']) async for row in cursor]


class MaintenanceRepository:
    """one durable checkpoint per guild, shared by conversion, linked edits and recovery."""

    def __init__(self, db: AsyncDatabase):
        self.db = db
        self.collection = db['ccboard_maintenance']

    async def imported_entries(self, guild_id: int) -> dict[int, dict]:
        fields = ('message_id', 'author_id', 'effective_author_id', 'starboard_message_id', 'net_points', 'positive_points', 'is_dirty')
        cursor = self.db[EntryRepository.COLLECTION].find({'guild_id': guild_id}, dict.fromkeys(fields, 1))
        return {row['message_id']: row async for row in cursor}

    async def imported_votes(self, guild_id: int) -> dict[int, dict[int, tuple[str, int, bool]]]:
        fields = ('message_id', 'user_id', 'emoji_str', 'point_value', 'is_super', 'removed')
        cursor = self.db[ReactionRepository.COLLECTION].find({'guild_id': guild_id}, dict.fromkeys(fields, 1))
        result = {}
        async for row in cursor:
            emoji = '' if row['removed'] else row['emoji_str']
            result.setdefault(row['message_id'], {})[row['user_id']] = (emoji, row['point_value'], row['is_super'])
        return result

    async def load(self, guild_id: int) -> dict | None:
        return await self.collection.find_one({'_id': guild_id})

    async def save(self, guild_id: int, data: dict, *, previous: str | None) -> bool:
        from pymongo.errors import DuplicateKeyError

        if previous is None:
            try:
                await self.collection.insert_one({'_id': guild_id, **data})
            except DuplicateKeyError:
                return False
            return True
        result = await self.collection.update_one({'_id': guild_id, 'revision': previous}, {'$set': data})
        return bool(result.matched_count)
