"""What is answered first when a request is wrong in more than one way.

The previous server settled who was asking before it looked at what they sent: authorization and
the space membership check ran ahead of binding, so a request with no session was answered 401, a
stranger to the space 404 and a member without the role 403, whatever its body held. Here a route
receives its values already validated, so a bad value is noticed before the route can check
anyone. This module puts the order back in one place, for every route.
"""

import inspect
from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from typing import NoReturn
from uuid import UUID

from fastapi import Request, Response
from fastapi.routing import APIRoute
from starlette.background import BackgroundTasks

from drover.data.tenancy import rehearsal
from drover.http import Problem

# The role the caller was last found to hold in the space they asked about.
admitted: ContextVar[str | None] = ContextVar("drover_admitted_role", default=None)

# The answers the previous server gave before binding. Anything else a route says is about the
# request's contents, and those are already known to be bad.
_FIRST = frozenset({401, 403, 404})


class _Reached(Exception):
    """The route got as far as using a value that did not validate."""


class _Unread:
    """Stands in for a value that did not validate. Using it in any way ends the rehearsal."""

    __slots__ = ()

    def _reached(self, *args: object, **kwargs: object) -> NoReturn:
        raise _Reached

    __getattr__ = __getitem__ = __call__ = _reached
    __bool__ = __len__ = __iter__ = __contains__ = __hash__ = _reached
    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = _reached
    __str__ = __bytes__ = __int__ = __index__ = __float__ = __format__ = _reached
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _reached


_UNREAD = _Unread()


async def refused_first(
    request: Request, member: Callable[[Request, UUID], Awaitable[tuple[object, str]]]
) -> Problem | Response | None:
    """The refusal a request with invalid values would have met before they were looked at.

    The matched route is run with its own checks and nothing to work on: each value that did not
    validate is a stand-in that stops the route the moment it is used, and no tenant scope it
    opens keeps a change. Routes check the caller before they use what the caller sent, so a route
    that refuses the caller says so here, and one that reaches the values has let the caller in.
    Runs only for a request that is already being refused, and reads no more of it. `member`
    finds the caller's role in a space, or refuses them.
    """
    route = request.scope.get("route")
    if not isinstance(route, APIRoute) or not inspect.iscoroutinefunction(route.endpoint):
        return None
    dependant = route.dependant
    values: dict[str, object] = {}
    for name in inspect.signature(route.endpoint).parameters:
        if name in (dependant.request_param_name, dependant.http_connection_param_name):
            values[name] = request
        elif name == dependant.response_param_name:
            values[name] = Response()
        elif name == dependant.background_tasks_param_name:
            values[name] = BackgroundTasks()
        else:
            values[name] = _UNREAD
    for field in dependant.path_params:
        if field.name in values and field.name in request.path_params:
            value, errors = field.validate(
                request.path_params[field.name], {}, loc=("path", field.name)
            )
            if not errors:
                values[field.name] = value
    admitted.set(None)
    try:
        with rehearsal():
            answer = await route.endpoint(**values)
    except Problem as problem:
        if problem.status not in _FIRST:
            return None
        # No role stands above an owner's or an admin's, so once the route has found one of them
        # in the space, what it refuses next is something in the request, not who is asking.
        if problem.status == 401:
            return problem
        role = admitted.get()
        space = request.path_params.get("space_id")
        if role is None and isinstance(space, UUID):
            # The route looked the caller up in a way of its own. One read settles who they are.
            try:
                _, role = await member(request, space)
            except Problem as first:
                return first if first.status in _FIRST else None
        return None if role in {"owner", "admin"} else problem
    # Whatever else stops the route (the stand-in, a refused write, a failure of its own) comes
    # after its checks let the caller in, and the request is answered as invalid either way.
    except Exception:  # noqa: BLE001
        return None
    # A limit on attempts was the previous server's to apply before binding as well. A route that
    # counts its caller does so right after checking them, and answers without a body.
    if isinstance(answer, Response) and answer.status_code == 429:
        return answer
    return None
