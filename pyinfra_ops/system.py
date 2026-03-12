#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.operations import apt, server, files
from pyinfra.facts.server import LinuxDistribution, Users, Which
from pyinfra.facts.files import File
from pathlib import Path
from core.config import get_config, run_as_user_args
from core.servers import get_server_ip
from core.facts import UvTools
import io

from .common import to_list, list_to_str


def home(username):
    """Return the home folder for the given user."""
    return '/root' if username == 'root' else f'/home/{username}'


@deploy('Put SSH key in user ~/.ssh folder')
def put_ssh_key(src, username, keyname=None, ssh_dir=None):
    """Puts ssh key in ~/.ssh using provided keyname. Also puts associated public key if found."""

    given_ssh_dir = ssh_dir
    ssh_dir = ssh_dir or home(username) + '/.ssh'

    local_key = Path(src).expanduser()
    if not keyname:
        keyname = local_key.name
    remote_key = f'{ssh_dir}/{keyname}'

    files.put(src=str(local_key),
              dest=remote_key,
              user=username, group=username,
              mode=600)

    files.put(src=str(local_key) + '.pub',
              dest=remote_key + '.pub',
              user=username, group=username,
              mode=644)

    if given_ssh_dir is None:
        # if we install the key in the default ssh dir, also make sure it's the default one
        files.template(src='core/files/ssh_config.j2',
                       dest=f'{ssh_dir}/config',
                       keyname=keyname,
                       user=username, group=username,
                       mode=644)

    return remote_key


@deploy('Remove SSH key')
def remove_ssh_key(username, keyname, ssh_dir=None):
    """Remove ssh key in ~/.ssh using provided keyname."""

    ssh_dir = ssh_dir or home(username) + '/.ssh'

    server.shell(f'rm -f {ssh_dir}/{keyname}*', name='Removing private key used for fetching git repos')


@deploy('Create unix user')
def create_unix_user(username, public_keys=None, shell=None, groups=None):
    if username not in host.get_fact(Users):
        server.user(user=username,
                    groups=groups,
                    shell=shell or '/bin/bash',
                    public_keys=public_keys)

        # we need to add these files manually, as `server.user` will not use `adduser`
        # from debian and so those files are not created automatically
        files.put(src='core/files/debian_bashrc',
                  dest=f'/home/{username}/.bashrc',
                  user=username, group=username)

        files.put(src='core/files/debian_profile',
                  dest=f'/home/{username}/.profile',
                  user=username, group=username)


@deploy('Deploy base system')
def deploy_base_system():
    cfg = get_config(host)

    # run 'apt modernize-sources' unconditionally
    distro = host.get_fact(LinuxDistribution)
    # FIXME: this test should be if apt.version >= 3
    if not (distro['name'] == 'Ubuntu' and distro['major'] < 24):  # old Ubuntu don't have it
        server.shell('apt modernize-sources -y')

    if cfg['system'].get('update', True):
        apt.update()
        apt.upgrade()

    apt.packages(['unattended-upgrades'], present=cfg['system'].get('unattended_upgrades', True))

    packages = [
        # base dependencies
        'systemd-timesyncd', 'vim', 'git', 'htop', 'iotop', 'tmux', 'moreutils',
        'rsync', 'curl', 'file', 'ncdu', 'gnupg',
        # dev dependencies
        'python3', 'build-essential', 'cmake', 'ripgrep', 'fzf',
    ]

    apt.packages(name='install dependencies',
                 packages=packages)

    server.shell('update-alternatives --set editor /usr/bin/vim.basic')

    # remove default non-root user, it is present by default in some VPS providers
    default_users = [
        'admin',     # gandi
        'debian',    # gandi, debian images
        'linuxuser', # vultr
    ]

    for user in default_users:
        server.user(user=user,
                    present=False)


@deploy('Deploy main user')
def deploy_main_user(user_cfg):
    username = user_cfg['name']
    create_unix_user(username,
                     public_keys=user_cfg['ssh_authorized_keys'],
                     shell=user_cfg.get('shell'),
                     groups=user_cfg.get('groups'))

    if privkey := user_cfg.get('ssh_private_key'):
        put_ssh_key(privkey, username)


@deploy('Configure firewall')
def configure_firewall(allow_ports=None, authorized_ips=None):
    allow_ports = allow_ports or []
    authorized_ips = authorized_ips or []

    apt.packages('ufw')

    # to allow only from certain ip:
    # ufw allow from 192.168.1.10 to any proto tcp port 80
    # ufw allow from 192.168.1.10    # should be sufficient, we just need to clear(allow) the host once, regardless of the ports

    cmds = ['ufw --force reset',
            'ufw default deny incoming',
            'ufw default allow outgoing',
            'ufw allow 22/tcp']  # always allow ssh

    ports = {'ssh': 22,
             'http': 80,
             'https': 443,
             'eth1': 30303,        # geth p2p
             'eth1_rpc': 8545,     # geth http api endpoint
             'eth2': 9000,         # lighthouse p2p
             'eth2_quic': 9001,    # lighthouse p2p over QUIC (since 4.5)
             'eth2_beacon': 5052,  # lighthouse beacon_node
             'grafana': 3000,      # grafana
             'monero': 18080,      # monero p2p
             'monero_rpc': 18081,  # monero rpc
             }

    for port in allow_ports:
        cmds += [f'ufw allow {ports.get(port, port)}']

    for srv in authorized_ips:
        ip = get_server_ip(srv)
        cmds += [f'ufw allow from {ip}']

    status = []
    if allow_ports:
        status += [f'ports {",".join(map(str, allow_ports))}']
    if authorized_ips:
        status += [f'hosts {",".join(authorized_ips)}']
    logger.warning(f'Firewall will allow {" and ".join(status)}')

    cmds += ['ufw --force enable']

    server.shell(cmds)


@deploy('Install the Rust programming language')
def install_rust(username, version=None):
    run_as_user = run_as_user_args(username)

    apt.packages('clang')

    # install rust using rustup
    commands = []
    if not host.get_fact(File, f'{home(username)}/.cargo/bin/rustup'):
        commands += ['curl https://sh.rustup.rs -sSf > /tmp/install_rustup.sh',
                     'sh /tmp/install_rustup.sh -y']

    if version is not None:
        commands += ['rustup update',
                     f'rustup default {version}']

    if username == 'root':
        # FIXME: this is not the best way to do it, we need to fix a way to put /root/.cargo on the path for root `sh`
        commands += ['ln -s /root/.cargo/bin/cargo /usr/local/bin/cargo',
                     'ln -s /root/.cargo/bin/rustup /usr/local/bin/rustup']

    server.shell(**run_as_user,
                 #name=f'Install rustup for user {username}',
                 commands=commands)


@deploy('Install the Go programming language')
def install_go(username, version=None):
    # install backports to get a recent version of go
    distro = host.get_fact(LinuxDistribution)
    lsb = distro['release_meta']
    if distro['name'] == 'Debian':
        apt.repo(src=f'deb http://deb.debian.org/debian {lsb["CODENAME"]}-backports main',
                 filename='backports')
        apt.update()
    else:
        logger.warning(f"Don't know how to install backports for distribution: {lsb['PRETTY_NAME']}")

    if version is not None:
        apt.packages(f'golang-{version}')
        files.line(path='/etc/profile.d/go.sh',
                   line=f'export PATH=$PATH:/usr/lib/go-{version}/bin')
    else:
        apt.packages('golang')


@deploy('Install NodeJS and (optionally) Webpack')
def install_nodejs(major_version=18, with_webpack=False):
    # install recent version of Node
    files.download(src=f'https://deb.nodesource.com/setup_{major_version}.x',
                   dest='/tmp/nodesource_setup.sh',
                   mode='755')
    server.shell(['/tmp/nodesource_setup.sh'])

    apt.packages(['nodejs'])
    if with_webpack:
        server.shell(['npm install -D webpack-cli',
                      'npm install -D webpack',
                      'npm install -D webpack-dev-server'],
                      _chdir='/root')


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
    if get_config(host)['system'].get('enable_unattended_upgrades', True) is False:
        logger.warning(f'Not enabling unattended-upgrades for {name}, config var is set to False')
        return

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


_UNATTENDED_UPGRADES = """## unattended upgrades for the {{ software }} software.

Unattended-Upgrade::Allowed-Origins {
    "{{ origin }}:{{ distro }}";
};
"""

def add_unattended_upgrades(name, origin, distro=None):
    """Add an unattended-upgrade file for the package(s) with the given name and origin repo."""
    distro = distro or '${distro_codename}'
    content = io.StringIO(_UNATTENDED_UPGRADES)
    filename = f'/etc/apt/apt.conf.d/52unattended-{name.lower()}-upgrades'
    files.template(name=f'Create unattended upgrades file for {name}',
                   src=content, dest=filename,
                   software=name, origin=origin, distro=distro)




@deploy('Install python packages using `uv tool`')
def install_uv_tools(username, packages):
    packages = to_list(packages)

    # install uv globally if needed
    if host.get_fact(Which, command='uv') is None:
        server.shell(['curl -LsSf https://astral.sh/uv/install.sh | env UV_INSTALL_DIR=/usr/local/bin sh'])

    uv_tools = [p['package'] for p in host.get_fact(UvTools, user=username)]
    logger.debug(f'already installed uv tools: {uv_tools}')

    cmds = []
    for package in packages:
        if package not in uv_tools:
            cmds += [f'uv tool install {package}']
        else:
            logger.warning(f'{package} already installed, not updating')

    if cmds:
        server.shell(**run_as_user_args(username),
                     commands=cmds)
