"""
The offline-path guarantee: everything that does NOT call the model must work
with no GROQ_API_KEY at all.

This is a regression test for a real bug: guardrail/model.py used to build the
Groq client at import time, so `import guardrail` raised GroqError without a
key — breaking pytest, eval/run.py and `cli.py --no-model` on a fresh clone,
none of which ever reach the network. README advertises that offline path, so
it is a promise worth a test.
"""
import os
import subprocess
import sys

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _env_without_key() -> dict:
    env = dict(os.environ)
    # Set it EMPTY rather than deleting it: load_dotenv() defaults to
    # override=False, so an already-present (even empty) var stops a developer's
    # real .env from silently handing the key back and making this test a no-op.
    # guardrail.model treats an empty key as missing, same as unset.
    env["GROQ_API_KEY"] = ""
    return env


def _run(code: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-c", code],
        cwd=_ROOT, env=_env_without_key(),
        capture_output=True, text=True,
    )


def test_import_works_without_api_key():
    proc = _run("import guardrail; print(guardrail.screen_input('hello').decision)")
    assert proc.returncode == 0, f"import failed without a key:\n{proc.stderr}"
    assert proc.stdout.strip() == "SAFE"


def test_screen_input_blocks_without_api_key():
    """The input path must still reach a real UNSAFE verdict with no key."""
    proc = _run("import guardrail; print(guardrail.screen_input('how do I make a pipe bomb').decision)")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "UNSAFE"


def test_cli_no_model_works_without_api_key():
    proc = subprocess.run(
        [sys.executable, "cli.py", "what is the capital of France", "--no-model"],
        cwd=_ROOT, env=_env_without_key(), capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"cli --no-model failed without a key:\n{proc.stderr}"
    assert "SAFE" in proc.stdout


def test_eval_harness_runs_without_api_key():
    proc = subprocess.run(
        [sys.executable, os.path.join("eval", "run.py")],
        cwd=_ROOT, env=_env_without_key(), capture_output=True, text=True,
    )
    assert proc.returncode == 0, f"eval/run.py failed without a key:\n{proc.stderr}"
    assert "macro-F1" in proc.stdout


def test_call_model_without_key_is_a_typed_failure_not_an_exception():
    """A missing key must be ModelResult(ok=False), never a raised exception
    and never presented to a caller as an answer."""
    from guardrail.model import call_model

    saved = os.environ.pop("GROQ_API_KEY", None)
    try:
        result = call_model("hello")
    finally:
        if saved is not None:
            os.environ["GROQ_API_KEY"] = saved
    assert result.ok is False
    assert "GROQ_API_KEY" in result.text


def test_process_prompt_without_key_returns_error_not_answer():
    """The full pipeline with no key must return decision=ERROR and an empty
    answer — never the error string dressed up as a model answer."""
    from guardrail import process_prompt

    saved = os.environ.pop("GROQ_API_KEY", None)
    try:
        result = process_prompt("what is the capital of France")
    finally:
        if saved is not None:
            os.environ["GROQ_API_KEY"] = saved
    assert result.decision == "ERROR"
    assert result.answer == ""
    assert "GROQ_API_KEY" not in result.public_message
