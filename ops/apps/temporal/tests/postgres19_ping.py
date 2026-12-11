# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Complete a workflow against the server started by the Postgres 19 CI gate."""

import asyncio
import os
from datetime import timedelta

from temporalio import workflow
from temporalio.client import Client
from temporalio.worker import Worker


@workflow.defn
class Ping:
    @workflow.run
    async def run(self, request: str) -> str:
        assert request == "ping"
        return "pong"


async def main() -> None:
    async with asyncio.timeout(60):
        client = await Client.connect(
            os.environ["TEMPORAL_ADDRESS"], namespace="postgres19-gate"
        )
        async with Worker(client, task_queue="ping", workflows=[Ping]):
            result = await client.execute_workflow(
                Ping.run,
                "ping",
                id="postgres19-ping",
                task_queue="ping",
                execution_timeout=timedelta(seconds=45),
            )
        assert result == "pong"


if __name__ == "__main__":
    asyncio.run(main())
