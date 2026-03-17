#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.operations import server
from pyinfra.facts.server import User, Which

from .common import to_list
from .facts import UvTools


def get_active_user(**kwargs) -> str:
    return (kwargs.get('_su_user') or
            kwargs.get('_sudo_user') or
            kwargs.get('_doas_user') or
            host.get_fact(User) or
            # it might happen that docker doesn't know which user is running the commands (TODO: investigate why!)
            # and so we default to 'root' (which is probably what docker is running as inside the container)
            'root')


def install_uv(**kwargs):
    """Install `uv`, either globally if the user is 'root', or in a local bin folder for the user."""
    if not host.get_fact(Which, 'uv', **kwargs):
        # if our user is root, install globally to /usr/local/bin (instead of /root/.local/bin)
        user = get_active_user(**kwargs)
        env_install_dir = 'env UV_INSTALL_DIR=/usr/local/bin' if user == 'root' else ''
        server.shell(name='Install `uv`',
                     commands=[f'curl -LsSf https://astral.sh/uv/install.sh | {env_install_dir} sh'],
                     **kwargs)


@deploy('Install python packages using `uv tool`')
def install_uv_tools(packages, **kwargs):
    user = get_active_user(**kwargs)
    packages = to_list(packages)

    uv_tools = [p['package'] for p in host.get_fact(UvTools, user=user)]
    logger.debug(f'already installed uv tools: {uv_tools}')

    cmds = []
    for package in packages:
        if package not in uv_tools:
            cmds += [f'uv tool install {package}']
        else:
            logger.warning(f'{package} already installed, not updating')

    if cmds:
        env = {'UV_TOOL_BIN_DIR': '/usr/local/bin'} if user == 'root' else {}
        server.shell(commands=cmds, _env=env, **kwargs)
