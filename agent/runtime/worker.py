"""Run: python -m agent.runtime.worker. API and workers share DATABASE_URL."""
import asyncio
import logging
import os
import signal
import time
from contextlib import suppress

import httpx
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from observability.instrumentation import configure_tracing, request_id, tracer
from agent.memory.store import Conflict, StateStore
from agent.planner.config import build_provider
from agent.runtime.engine import Runtime, TERMINAL
from gateway.auth import DEFAULT_PERMISSIONS
from gateway.catalog import build_registry
from tools.adapters.http import HTTPAdapter
from tools.gateway import ToolGateway
from tools.registry.core import Principal


class Worker:
    def __init__(self, runtime, allowed_permissions=None):
        self.runtime, self.store = runtime, runtime.store
        self.queue = self.store.queue
        self.allowed_permissions = frozenset(allowed_permissions if allowed_permissions is not None else os.getenv('API_PERMISSIONS', DEFAULT_PERMISSIONS).split())

    async def run_once(self):
        job = self.queue.claim()
        if job is None:
            return False
        task = asyncio.current_task()
        async def heartbeat():
            while True:
                await asyncio.sleep(self.queue.lease_seconds / 3)
                if not self.queue.renew(job):
                    task.cancel()
                    return
        renewer = asyncio.create_task(heartbeat())
        retry = False
        try:
            state = self.store.get(job['execution_id'], job['owner'])
            principal = Principal(state.user_id, frozenset(state.execution_permissions or []) & self.allowed_permissions)
            rid_token = request_id.set(state.trace_headers.get('x-request-id', ''))
            try:
                context = TraceContextTextMapPropagator().extract(state.trace_headers)
                with tracer.start_as_current_span('worker.execution', context=context):
                    result = await self.runtime.run(state, principal)
                retry = result.status not in TERMINAL or self.store.saga.retryable(result)
            finally:
                request_id.reset(rid_token)
        except Conflict:
            retry = True
        except asyncio.CancelledError:
            retry = True
            raise
        except Exception:
            logging.getLogger('framework.worker').exception('worker job failed')
            retry = True
        finally:
            renewer.cancel()
            with suppress(asyncio.CancelledError):
                await renewer
            self.queue.finish(job, retry=retry)
        return True

    async def serve(self, stop=None):
        next_purge = 0
        while stop is None or not stop.is_set():
            if time.monotonic() >= next_purge:
                self.store.memory.purge()
                next_purge = time.monotonic() + 60
            if not await self.run_once():
                await asyncio.sleep(.25)


async def main():
    from prometheus_client import start_http_server
    os.environ.setdefault('SERVICE_NAME', 'worker')
    configure_tracing()
    start_http_server(int(os.getenv('WORKER_METRICS_PORT', '9101')), addr='0.0.0.0')
    async with httpx.AsyncClient() as client:
        store = StateStore(os.getenv('DATABASE_URL', 'sqlite:///executions.db'))
        gateway = ToolGateway(build_registry(), HTTPAdapter(client))
        runtime = Runtime(gateway, build_provider(client), store)
        if os.getenv('LLM_JUDGE', '').lower() == 'true':
            from agent.evaluator.judge import OpenAIJudge
            runtime.judge = OpenAIJudge(runtime.provider)
        stop = asyncio.Event()
        asyncio.get_running_loop().add_signal_handler(signal.SIGTERM, stop.set)
        try:
            await Worker(runtime).serve(stop)
        finally:
            from opentelemetry import trace
            provider = trace.get_tracer_provider()
            if hasattr(provider, 'shutdown'):
                provider.shutdown()


if __name__ == '__main__':
    asyncio.run(main())
