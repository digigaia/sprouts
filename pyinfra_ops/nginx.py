#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pyinfra.api import deploy
from pyinfra.operations import apt, files, server, systemd
from collections.abc import Sequence


@deploy('Install nginx')
def install():
    apt.packages(name='Install nginx',
                 packages=['nginx'])

    files.link(name='Remove default nginx site',
               path='/etc/nginx/sites-enabled/default',
               present=False)


@deploy('Install Doge 404 error pages')
def install_doge_errors():
    # install default 404 page
    for f in ['404.html', 'doge404.css', '404-thisisdog.jpg']:
        files.put(src=f'files/{f}', dest=f'/var/www/errors/{f}')


@deploy('Deploy nginx config for a given server name')
def deploy_config(server_name, src='templates/nginx_staticserver.j2', **kwargs):
    files.template(name=f'Copy nginx config for {server_name}',
                   src=src,
                   dest=f'/etc/nginx/sites-available/{server_name}',
                   # root=f'/home/{username}/www/{name}',
                   server_name=server_name,
                   **kwargs)

    files.link(name=f'Activate nginx config for {server_name}',
               path=f'/etc/nginx/sites-enabled/{server_name}',
               target=f'/etc/nginx/sites-available/{server_name}')


def restart():
    systemd.service(name='Restart nginx', service='nginx', restarted=True)


@deploy('Install Certbot')
def install_certbot():
    # TODO: if certbot already installed skip the whole thing

    apt.packages(['snapd', 'cron'])
    apt.packages('certbot', present=False)

    server.shell(['snap install core',
                  'snap refresh core',
                  'snap install --classic certbot'])


@deploy('Request SSL certificate')
def request_certificate(domains, contact_email):
    if isinstance(domains, str):
        domains = domains
    elif isinstance(domains, Sequence):
        domains = ','.join(domains)
    else:
        raise ValueError(f'Invalid domains specification: {domains}')

    server.shell(name=f'Requesting certificate for {domains}',
                 commands=[f'/snap/bin/certbot --nginx --non-interactive '
                           f'-m {contact_email} --agree-tos '
                           f'-d {domains}'])
