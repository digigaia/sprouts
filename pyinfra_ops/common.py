#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
import inspect
import os

from pydantic import BaseModel, ConfigDict
from pyinfra import host, logger
from pyinfra.facts.server import User


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', validate_assignment=True)


def to_list(s) -> list:
    return s if isinstance(s, list) else [s]


def list_to_str(lst, sep=' ') -> str:
    return sep.join(lst) if isinstance(lst, list) else lst


def localpath(path: str | os.PathLike) -> Path:
    # find the location of the calling file by going up 1 level in the stack frame
    file = Path(inspect.currentframe().f_back.f_code.co_filename)

    return file.parent / path


def run_as_user_args(username):
    # TODO: check whether we really want to force the use when on @docker or @local
    if str(host).startswith('@docker'):
        # in docker, we run as root
        return {}
    elif str(host) == '@local':
        # locally, we run as the same user as the one running pyinfra
        return {}
    else:
        return {'_su_user': username,
                '_use_su_login': True}


# FIXME: investigate why no user when root in container
# NOTE: we can't use this from a function that has been wrapped as a deploy, because the `deploy` decorator
#       will pop global args from the kwargs before calling our wrapped function, which will not be able
#       to properly detect the user which we want to use (eg: _su_user in kwargs).
#       The calling function needs to be either naked, or maybe could be wrapped as an `Operation`
#       instead (we would need to check that it works), or needs to pass the user directly as an arg.
def get_active_user(**kwargs) -> str:
    """Return the name of the user that will perform a pyinfra operation by inspecting the passed kwargs.

    WARNING: Do not call from within a `@deploy` decorated function, you will not get what you expect.
    """
    return (kwargs.get('_su_user') or
            kwargs.get('_sudo_user') or
            kwargs.get('_doas_user') or
            host.get_fact(User) or
            # it might happen that docker doesn't know which user is running the commands (TODO: investigate why!)
            # and so we default to 'root' (which is probably what docker is running as inside the container)
            'root')
