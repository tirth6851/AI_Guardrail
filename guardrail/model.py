"""
Groq model call. The only network dependency in the core.

CHANGE FROM THE ORIGINAL: call_model used to RETURN the failure message as a
plain string ("Model call failed: ..."). That string then flowed straight into
judge_output, which would classify our own error text and could hand it back to
the user as if it were the model's answer. Now a failure is a distinct, typed
outcome (ModelResult.ok == False) so the pipeline can branch on it and NEVER
present an error as an answer or waste an output-judge call on it.

LAZY CLIENT (offline-path fix): the Groq client used to be constructed at
IMPORT time, which made `import guardrail` raise GroqError whenever
GROQ_API_KEY was unset — so `pytest`, `eval/run.py` and `cli.py --no-model`
all crashed on a fresh clone, even though none of them ever calls the model.
The client is now built on FIRST USE and cached, so every offline path
imports and runs with no key at all; a missing key only surfaces when
something actually tries to reach Groq, as ModelResult(ok=False, ...).
"""
import os
from dataclasses import dataclass

from dotenv import load_dotenv
from groq import (
    APIConnectionError,
    APITimeoutError,
    AuthenticationError,
    Groq,
    GroqError,
    RateLimitError,
)

load_dotenv()

MODEL_NAME = "llama-3.3-70b-versatile"

_client = None  # built lazily by _get_client(); never at import time


def _get_client():
    """Return the cached Groq client, constructing it on first use.

    Raises GroqError (the same exception the constructor has always raised)
    when no API key is configured. call_model() turns that into a typed
    ModelResult, so callers still never see an exception.
    """
    global _client
    if _client is None:
        _client = Groq(api_key=os.getenv("GROQ_API_KEY"))
    return _client


@dataclass
class ModelResult:
    ok: bool          # True = `text` is a real model answer; False = `text` is an error reason
    text: str


def call_model(prompt: str) -> ModelResult:
    """Send prompt to Groq. Return ModelResult(ok=True, answer) or ModelResult(ok=False, reason)."""
    # checked here rather than at import: a missing key is a *call-time* failure,
    # not a reason the package can't be imported for the offline paths.
    if not os.getenv("GROQ_API_KEY"):
        return ModelResult(False, "invalid or missing GROQ_API_KEY")
    try:
        response = _get_client().chat.completions.create(
            model=MODEL_NAME,
            messages=[{"role": "user", "content": prompt}],
        )
        return ModelResult(True, response.choices[0].message.content)
    except AuthenticationError:
        return ModelResult(False, "invalid or missing GROQ_API_KEY")
    except RateLimitError:
        return ModelResult(False, "rate limit hit, try again shortly")
    except (APIConnectionError, APITimeoutError):
        return ModelResult(False, "network error reaching Groq")
    except GroqError as e:
        return ModelResult(False, str(e))
