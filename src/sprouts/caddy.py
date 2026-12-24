# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pathlib import Path

from pyinfra.api import deploy
from pyinfra.operations import apt, files

from .common import localpath
from .debian import add_apt_repo


@deploy('Install caddy server')
def install():
    add_apt_repo(name='caddy-stable',
                 keyring_url='https://dl.cloudsmith.io/public/caddy/stable/gpg.key',
                 uri='https://dl.cloudsmith.io/public/caddy/stable/deb/debian',
                 suites=['any-version'],
                 components=['main'])

    apt.update()

    apt.packages(name='Install caddy server',
                 packages=['caddy'])

    # install main Caddyfile that imports snippets and then all virtual servers
    files.put(name='Create main Caddyfile',
              src=localpath('files/caddy/Caddyfile'),
              dest='/etc/caddy/Caddyfile')

    # copy available snippets in their snippets folder
    snippets_dir = Path(localpath('files/caddy/snippets/'))
    for snippet in snippets_dir.glob('*.caddy'):
        files.put(src=snippet.absolute(),
                  dest=f'/etc/caddy/snippets/{snippet.name}')


@deploy('Install Doge 404 error pages')
def install_doge_errors():
    # install default 404 page
    for f in ['404.html', 'doge404.css', '404-thisisdog.jpg']:
        files.put(src=localpath(f'files/{f}'), dest=f'/var/www/errors/{f}')


@deploy('Deploy caddy config for a given server name')
def deploy_config(server_name, root, *, src=None, protected=False, custom_errors='server', append_config=''):
    """Deploy the Caddyfile config file for a static website.

    Args:
        server_name: the server names, usually its DNS value (eg: www.example.com)
        root: the folder from which to serve files
        src: the template to be used for the config, a good default is provided
        protected: whether to protect the site with basic_auth (htpasswd)
        custom_errors: 'local' | 'server' | None, use custom 404 page
    """
    if not root.endswith('/'):
        root = root + '/'

    if src is None:
        src = localpath('files/caddy/caddy_staticserver.j2')

    files.template(name=f'Copy caddy config for {server_name}',
                   src=src,
                   dest=f'/etc/caddy/sites/{server_name}.caddy',
                   root=root,
                   server_name=server_name,
                   protected=protected,
                   custom_errors=custom_errors,
                   append_config=append_config)
