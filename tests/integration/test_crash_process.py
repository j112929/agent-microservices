"""Actually SIGKILL a separate worker after a successful tool checkpoint."""
import asyncio
import os
from pathlib import Path
import subprocess
import sys
import time

from agent.memory.store import StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.models import ExecutionRequest, State
from agent.runtime.worker import Worker


async def test_killed_worker_recovers_without_repeating_checkpointed_tool(stack, tmp_path):
    gateway, principal = stack
    url = f'sqlite:///{tmp_path}/killed.db'
    marker = tmp_path / 'checkpoint.marker'
    store = StateStore(url, lease_seconds=.3)
    request = ExecutionRequest(intent='profile', background=True)
    state = State.new(request, principal.user_id)
    state.execution_permissions = sorted(principal.permissions)
    store.create(state, '', request.model_dump())
    script = '''
import asyncio,sys
from pathlib import Path
from agent.memory.store import StateStore
from agent.planner.providers import MockProvider
from agent.runtime.engine import Runtime
from agent.runtime.worker import Worker
from gateway.catalog import build_registry
from tools.gateway import ToolGateway
class Adapter:
    async def execute(self,*args):
        return {'user_id':'demo','preferences':['battery']}
class BlockAfterCheckpoint(MockProvider):
    async def decide(self,state,tools):
        if state.tool_results:
            Path(sys.argv[2]).write_text('checkpoint committed')
            await asyncio.sleep(60)
        return await super().decide(state,tools)
async def main():
    store=StateStore(sys.argv[1],lease_seconds=.3)
    runtime=Runtime(ToolGateway(build_registry(),Adapter()),BlockAfterCheckpoint(),store)
    await Worker(runtime).run_once()
asyncio.run(main())
'''
    process = subprocess.Popen([sys.executable, '-c', script, url, str(marker)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(100):
            if marker.exists():
                break
            assert process.poll() is None, 'worker exited before checkpoint'
            await asyncio.sleep(.02)
        assert marker.exists()
        process.kill()
        process.wait(timeout=3)
        await asyncio.sleep(.35)
        async def never_repeat(*args):
            raise AssertionError('checkpointed tool repeated')
        gateway.adapter.execute = never_repeat
        worker = Worker(Runtime(gateway, MockProvider(), StateStore(url, lease_seconds=.3)), principal.permissions)
        assert await worker.run_once()
        result = store.get(state.execution_id, principal.user_id)
        assert result.status == 'COMPLETED', result.final_response
        assert result.tool_calls == 1
        assert result.token_usage == 60  # successful call + crashed reservation + recovered response
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()
