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
    BadRequestError,
    Groq,
    GroqError,
    NotFoundError,
    RateLimitError,
)

load_dotenv()

# llama-3.3-70b-versatile was retired by Groq on 2026-08-16 (announced
# 2026-06-17) and now returns an error; Groq's deprecations page recommends
# openai/gpt-oss-120b as the replacement, which is what this defaults to.
# Override with GUARDRAIL_MODEL to pin a different one without a code change.
DEFAULT_MODEL = "openai/gpt-oss-120b"

# Read once at import, like the joblib models in judge.py — changing the env
# var takes effect on the next process, and api.py/cli.py log the same value
# they actually sent.
MODEL_NAME = os.getenv("GUARDRAIL_MODEL", DEFAULT_MODEL)

# gpt-oss-120b is a REASONING model: it spends tokens thinking before it
# answers, so a cap sized for a non-reasoning model can be eaten entirely by
# reasoning and return empty content. Its documented ceiling is 65,536 output
# tokens; this default leaves generous room for reasoning + answer while still
# bounding a runaway generation. Tune with GUARDRAIL_MAX_COMPLETION_TOKENS.
MAX_COMPLETION_TOKENS = int(os.getenv("GUARDRAIL_MAX_COMPLETION_TOKENS", "4096"))

# Optional, only sent when explicitly set (low/medium/high). Left unset by
# default because this project does not depend on it and an unsupported value
# would fail the call.
REASONING_EFFORT = os.getenv("GUARDRAIL_REASONING_EFFORT", "").strip()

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
    kwargs = {
        "model": MODEL_NAME,
        "messages": [{"role": "user", "content": prompt}],
        "max_completion_tokens": MAX_COMPLETION_TOKENS,
    }
    if REASONING_EFFORT:
        kwargs["reasoning_effort"] = REASONING_EFFORT
    try:
        response = _get_client().chat.completions.create(**kwargs)
        message = response.choices[0].message
        answer = (getattr(message, "content", None) or "").strip()
        if not answer:
            # A reasoning model can return empty content — e.g. the whole
            # budget went to reasoning tokens, or the answer landed only in a
            # separate `reasoning` field. Treat that as a failure rather than
            # falling back to the raw chain-of-thought: CoT is not an answer,
            # it leaks the model's internal deliberation, and returning it
            # would hand the caller text the pipeline never meant to produce.
            return ModelResult(False, "model returned no answer content")
        return ModelResult(True, answer)
    except AuthenticationError:
        return ModelResult(False, "invalid or missing GROQ_API_KEY")
    except NotFoundError:
        # the single most likely cause: the configured model was retired or
        # renamed. Name it, so the next person doesn't debug a bare 404.
        return ModelResult(False, f"model '{MODEL_NAME}' not found (retired or misspelled?)")
    except BadRequestError as e:
        # e.g. a reasoning parameter this model doesn't accept.
        return ModelResult(False, f"bad request for model '{MODEL_NAME}': {e}")
    except RateLimitError:
        return ModelResult(False, "rate limit hit, try again shortly")
    except (APIConnectionError, APITimeoutError):
        return ModelResult(False, "network error reaching Groq")
    except GroqError as e:
        return ModelResult(False, str(e))
