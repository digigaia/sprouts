# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra import host
from pyinfra.api import deploy
from pyinfra.operations import apt, server, files, systemd
from pyinfra.facts.files import FileContents
from pyinfra.facts.server import Command, Locales, Users
import io

from .common import to_list, list_to_str
from .system import get_system_info, show_system_info


@deploy('Configure locales')
def configure_locale(default='C.UTF-8', generate=None):
    """Configure the default and available locales on the system.

    This will:
     - set the provided default locale
     - generate additional locales to be available for use. This can be useful
       in the case of a server, where we want a `C.UTF-8` locale to be the default,
       but would like to have others (e.g.: `en_US.UTF-8`) to be available for
       users when logging over SSH.
    """
    match generate:
        case None:
            generate = []
        case str(l):
            generate = [l]
        case list():
            pass
        case _:
            raise ValueError(f'Invalid value for list of locales to generate: {generate}')

    if default not in generate:
        generate.append(default)

    # check whether we actually have to do something
    installed_locales = host.get_fact(Locales)

    if all(locale in installed_locales for locale in generate):
        # locale is already available, no need to install or generate anything
        # just set default locale if needed
        if host.get_fact(FileContents, path='/etc/default/locale') == [f'LANG={default}']:
            return

        commands = [f"echo LANG={default} > /etc/default/locale"]

    else:
        # install the `locales` package, generate the locales we want and set the default one
        apt.packages(['locales'], update=True)
        commands = list(f"sed -i -e 's/# {locale} UTF-8/{locale} UTF-8/' /etc/locale.gen"
                        for locale in generate)
        commands += [
            "dpkg-reconfigure --frontend=noninteractive locales",
            f"update-locale LANG={default}"
        ]

    server.shell(commands)


@deploy('Deploy Debian/Ubuntu base system')
def deploy_base_system(update=True, with_unattended_upgrades=True):
    show_system_info()

    configure_locale(default='C.UTF-8', generate='en_US.UTF-8')

    # run 'apt modernize-sources' unconditionally if we can (ie: apt version >= 3)
    apt_version = host.get_fact(Command, 'apt --version').split()[1]  # first field is 'apt', 2nd is version
    apt_major_version = int(apt_version.split('.')[0])
    if apt_major_version >= 3:
        server.shell('apt modernize-sources -y')

    if update:
        apt.update()
        apt.upgrade()

    apt.packages(['unattended-upgrades'], present=with_unattended_upgrades)

    packages = [
        # base dependencies
        'systemd-timesyncd', 'vim', 'git', 'htop', 'iotop', 'tmux', 'moreutils',
        'rsync', 'curl', 'file', 'ncdu', 'gnupg',
        'acl',  # 'acl' is needed if we want to use pyinfra to push files to a given user, as it uses setfacl remotely
        # dev dependencies
        'python3', 'build-essential', 'cmake'  # TODO: move build-essential and cmake in a different func
    ]

    apt.packages(packages=packages)

    server.shell(name='configure vim to be the default editor',
                 commands=['update-alternatives --set editor /usr/bin/vim.basic'])

    # remove default non-root user, it is present by default in some VPS providers
    default_users = [
        'admin',     # gandi
        'debian',    # gandi, debian images, ovh, infomaniak (default debian image)
        'linuxuser', # vultr
    ]
    active_users = host.get_fact(Users)

    for user in default_users:
        if user in active_users:
            # we're assuming a debian system, so use this instead of pyinfra generic `server.user(present=False)`
            server.shell(f'deluser --remove-all-files {user}')


def format_apt_sources_files(props: dict) -> str:
    flattened = [(k, list_to_str(v)) for k, v in props.items()]
    return '\n'.join(f'{k}: {v}' for k, v in flattened) + '\n'  # add newline at end of file


# nice article about the deb822 format: https://blobfolio.com/2022/deb822-and-apt-key/
# reference: https://wiki.debian.org/SourcesList
def add_apt_repo(*, name, keyring_url, uri, suites=None, components=None):
    keyring_name = f'{name.lower()}-archive-keyring'
    keyring_file = f'/usr/share/keyrings/{keyring_name}.gpg'
    apt_source_file = f'/etc/apt/sources.list.d/{name}.sources'

    # import GPG signing key
    server.shell(name=f'Import {name} GPG signing key',
                 commands=[
                     # 'mkdir -p --mode 755 /usr/share/keyrings',
                     f'curl -fsSL {keyring_url} | gpg --dearmor > {keyring_file}',
                 ])

    # create apt sources file, using new deb822 format
    repo_properties = {
        'Enabled': 'yes',
        'Types': 'deb',
        'URIs': uri,
        'Suites': suites,
        'Components': components,
        'Signed-By': keyring_file,
    }
    repo_file = io.StringIO(format_apt_sources_files(repo_properties))

    files.put(name=f'Add {name} APT repo',
              src=repo_file, dest=apt_source_file)


def enable_unattended_upgrades(name, *, origins=None, origins_pattern=None):
    if origins is None and origins_pattern is None:
        raise ValueError("You need to specify either 'origins' or 'origins_pattern' "
                         f"to enable unattended-upgrades for {name}")
    lines = [f'## unattended upgrades for the {name} software']

    if origins:
        lines.extend(['', 'Unattended-Upgrade::Allowed-Origins {'])
        lines.extend(f'        "{line}";' for line in to_list(origins))
        lines.append('};')

    if origins_pattern:
        lines.extend(['', 'Unattended-Upgrade::Origins-Pattern {'])
        lines.extend(f'        "{line}";' for line in to_list(origins_pattern))
        lines.append('};')

    lines.append('')

    files.put(name=f'Add unattended-upgrades config for {name}',
              src=io.StringIO('\n'.join(lines)),
              dest=f'/etc/apt/apt.conf.d/52unattended-{name.lower()}-upgrades')


def enable_persistent_journal():
    """Tell systemd-journald to write logs to disk instead of keeping them in-memory."""
    # create journal directory
    cmds = ['mkdir -p /var/log/journal',
            'systemd-tmpfiles --create --prefix /var/log/journal']
    server.shell(cmds)

    # configure systemd journald to use persistent logs
    files.line(path='/etc/systemd/journald.conf',
               line='^#?Storage=.*$',
               replace='Storage=persistent')

    # restart and flush current in-memory logs to disk
    systemd.service('systemd-journald', restarted=True)
    server.shell(['journalctl --flush'])


# TODO: make this a pyinfra operation?
def add_llvm_repo(llvm_version=None):
    """Add the Debian/Ubuntu LLVM repo.

    `llvm_version` can either be a specific LLVM version or `None`, in which
    case the latest LLVM version will be used.
    """
    distro = get_system_info()['distro']['release_meta']['CODENAME']
    uri = f'http://apt.llvm.org/{distro}/'
    suite = f'llvm-toolchain-{distro}'
    if llvm_version is not None:
        suite = f'{suite}-{llvm_version}'

    add_apt_repo(name='llvm',
                 keyring_url='https://apt.llvm.org/llvm-snapshot.gpg.key',
                 uri=uri,
                 suites=[suite],
                 components=['main'])
