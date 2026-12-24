# SPDX-License-Identifier: Apache-2.0
"""nova_core.tasks.retention | run reviewed guild expiry once per day."""

import time
from datetime import timedelta

from nova_core.client import retention
from nova_core.client.core import config
from nova_core.tasks.base import BaseTask


class RetentionTask(BaseTask):
    name = 'RetentionTask'
    interval = timedelta(days=1)

    async def run(self) -> None:
        for guild_id in list(config.valid_guilds):
            if retention.active(guild_id):
                now = int(time.time())
                repo = retention.repository()
                await retention.expire_history(guild_id, repo, now - retention.HISTORY_SECONDS)
                await retention.expire_logs(guild_id, repo, now - retention.LOG_SECONDS)


retention_task = RetentionTask()
