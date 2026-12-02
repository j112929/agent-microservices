import os
from agent.planner.providers import MockProvider, OpenAIProvider


def build_provider(client):
    mode = os.getenv('LLM_PROVIDER', 'openai' if os.getenv('LLM_BASE_URL') else 'mock')
    if mode == 'mock':
        return MockProvider()
    if mode != 'openai':
        raise ValueError('LLM_PROVIDER must be mock or openai')
    return OpenAIProvider(client, os.environ['LLM_BASE_URL'], os.getenv('LLM_API_KEY', ''), os.environ['LLM_MODEL'])
