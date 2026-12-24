# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra import host, logger
from pyinfra.facts.server import LsbRelease
from pyinfra.operations import apt, python

from .debian import add_apt_repo, enable_unattended_upgrades


def install_tailscale(with_unattended_upgrades=True):
    lsb = host.get_fact(LsbRelease)
    distro = lsb['id'].lower()       # Debian, Ubuntu, ...
    suite = lsb['codename'].lower()  # bookworm, trixie, ...

    # FIXME: use `extrepo` here instead
    add_apt_repo(name='tailscale',
                 keyring_url=f'https://pkgs.tailscale.com/stable/{distro}/{suite}.gpg',
                 uri=f'https://pkgs.tailscale.com/stable/{distro}',
                 suites=[suite],
                 components=['main'])

    apt.update()
    apt.packages('tailscale')

    if with_unattended_upgrades:
        # TODO: check that this commented line is now covered by the one after
        # add_unattended_upgrades('Tailscale', 'pkgs.tailscale.com')
        enable_unattended_upgrades('Tailscale', origins=['Tailscale:*'])

    def show_instructions_tailscale():
        logger.warning('='*120)
        logger.warning('Tailscale has been installed. Please run the following to connect to your tailnet:')
        logger.warning('')
        logger.warning('    sudo tailscale up')
        logger.warning('')
        logger.warning('='*120)

    python.call(show_instructions_tailscale)
