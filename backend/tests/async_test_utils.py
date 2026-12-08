import inspect
from typing import Any, Coroutine


def run_sync(coro: Coroutine) -> Any:
    """
    Lightweight, deterministic coroutine runner that steps coroutines
    directly without requiring an OS socket-pair or Windows IOCP event loop.
    Safe for isolated and sandboxed test environments.
    """
    try:
        val = coro.send(None)
        while True:
            if inspect.iscoroutine(val):
                try:
                    res = run_sync(val)
                    val = coro.send(res)
                except Exception as exc:
                    val = coro.throw(exc)
            else:
                val = coro.send(None)
    except StopIteration as e:
        return e.value
