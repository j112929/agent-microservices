"""Idempotent bootstrap for additive queue/approval/effect tables; run before replicas."""
import os
from agent.memory.store import StateStore
from agent.memory.approvals import Approvals
from services.operations import Operations

if __name__ == '__main__':
    url = os.getenv('DATABASE_URL', 'sqlite:///executions.db')
    store = StateStore(url)
    Approvals(store.engine)
    Operations(os.getenv('SERVICE_DATABASE_URL', url))
    print('Execution, queue, approval and effect tables are ready.')
