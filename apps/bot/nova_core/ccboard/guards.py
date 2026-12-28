# SPDX-License-Identifier: Apache-2.0
"""nova_core.ccboard.guards | shared maintenance checks and per-guild ownership."""

from nova_core.client.core import config
from nova_core.config import GuildConfig


class MaintenanceBlockedError(Exception):
    """operator-visible maintenance precondition."""

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def check_board_settings(snapshot: GuildConfig) -> None:
    current = config.guild(snapshot.id)
    if current.ccboard != snapshot.ccboard or current.intake != snapshot.intake:
        raise MaintenanceBlockedError('board settings changed during maintenance, inspect the partial run')


running: set[int] = set()
