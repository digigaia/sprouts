# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.operations import server
from pyinfra.facts.server import Which

from .common import get_active_user, run_as_user_args, to_list
from .facts import UvTools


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
def install_uv_tools(username, packages, python=None):
    packages = to_list(packages)

    uv_tools = [p['package'] for p in host.get_fact(UvTools, user=username)]
    logger.debug(f'already installed uv tools: {uv_tools}')

    cmds = []
    if python is not None:
        opts = f'--python {python}'
    else:
        opts = ''
    for package in packages:
        package_name = package.split('[')[0]  # remove package features
        if package_name not in uv_tools:
            cmds += [f'uv tool install {opts} {package}']
        else:
            logger.warning(f'{package} already installed, not updating')

    if cmds:
        env = {'UV_TOOL_BIN_DIR': '/usr/local/bin'} if username == 'root' else {}
        server.shell(**run_as_user_args(username),
                     _env=env,
                     commands=cmds)


@deploy('Remove python packages using `uv tool`')
def uninstall_uv_tools(username, packages):
    packages = to_list(packages)

    uv_tools = [p['package'] for p in host.get_fact(UvTools, user=username)]
    logger.debug(f'already installed uv tools: {uv_tools}')

    cmds = []
    for package in packages:
        package_name = package.split('[')[0]  # remove package features
        if package_name in uv_tools:
            cmds += [f'uv tool uninstall {package_name}']
        else:
            logger.warning(f'{package_name} not installed, cannot remove it!')

    if cmds:
        env = {'UV_TOOL_BIN_DIR': '/usr/local/bin'} if username == 'root' else {}
        server.shell(**run_as_user_args(username),
                     _env=env,
                     commands=cmds)
