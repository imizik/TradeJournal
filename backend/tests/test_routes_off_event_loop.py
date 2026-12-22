"""A read that uses the database must not run on the event loop.

An ``async def`` route's blocking query runs on the loop itself. When slow quote reads hold every pooled connection, the
next one waits there for up to 30 seconds, and until it stops waiting nothing else is answered, ``/health`` included.
A plain ``def`` waits in the threadpool instead."""

import inspect

from fastapi.routing import APIRoute

from app.database import get_session
from app.main import app

# Creates its row on first use, so two at once must not run side by side.
ON_THE_LOOP = {"get_workspace"}


def _routes(router):
    for route in router.routes:
        if isinstance(route, APIRoute):
            yield route
        elif included := getattr(route, "original_router", None):
            yield from _routes(included)


def _uses_database(dependant) -> bool:
    return any(d.call is get_session or _uses_database(d) for d in dependant.dependencies)


def test_database_reads_run_in_the_threadpool():
    reads = [r for r in _routes(app) if "GET" in r.methods and _uses_database(r.dependant)]
    assert len(reads) > 30  # the walk found the app's routes
    assert {r.endpoint.__name__ for r in reads if inspect.iscoroutinefunction(r.endpoint)} == ON_THE_LOOP
