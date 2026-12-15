"""One first-draw program request, shared by the signal-relay, scout-handoff and rail-junction generators."""
from hashlib import sha256

from chronoharness.harness.llm_client import UnifiedLLMClient, extract_js_code


def digest(text):
    return sha256(text.encode()).hexdigest()


def prompt_digest(system, brief):
    return digest(system + "\n" + brief)


def request_program(model, system, brief):
    """Ask once and return (code, response): the first response is the program of record. Retries inside the client are not archived."""
    response = UnifiedLLMClient(model, max_tokens=4096).chat(system, [{"role": "user", "content": brief}])
    return extract_js_code(response.text), response
