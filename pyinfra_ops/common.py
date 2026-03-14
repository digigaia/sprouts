#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pathlib import Path
import inspect
import os

from pyinfra import host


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
