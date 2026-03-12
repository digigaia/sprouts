#!/usr/bin/env python3
# -*- coding: utf-8 -*-

def install_tailscale():
    lsb = host.get_fact(LsbRelease)
    distro = lsb['id'].lower()       # Debian, Ubuntu, ...
    suite = lsb['codename'].lower()  # bookworm, trixie, ...

    # FIXME: use `extrepo` here instead
    add_apt_repo(name='tailscale',
                 keyring_url=f'https://pkgs.tailscale.com/stable/{distro}/{suite}.gpg',
                 uri=f'https://pkgs.tailscale.com/stable/{distro}',
                 suites=[suite],
                 components=['main'])

    enable_unattended_upgrades('Tailscale', origins=['Tailscale:*'])

    apt.update()
    apt.packages('tailscale')

    cfg = get_config(host)
    if cfg['system'].get('unattended_upgrades', True):
        add_unattended_upgrades('Tailscale', 'pkgs.tailscale.com')

    def show_instructions_tailscale():
        logger.warning('='*120)
        logger.warning('Tailscale has been installed. Please run the following to connect to your tailnet:')
        logger.warning('')
        logger.warning('    sudo tailscale up')
        logger.warning('')
        logger.warning('='*120)

    python.call(show_instructions_tailscale)
