#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.operations import apt, server, files
from pyinfra.facts.server import Arch, Command, LinuxDistribution, Users, Which
from pyinfra.facts.files import File
from pathlib import Path
import io

from .common import to_list, list_to_str, localpath, run_as_user_args


def get_system_info():
    nproc = int(host.get_fact(Command, 'nproc'))
    mem = host.get_fact(Command, 'free -k | grep Mem').split()[1]
    mem = int(mem)

    arch = host.get_fact(Arch)
    if arch == 'x86_64':
        arch = 'amd64'
    elif arch == 'aarch64':
        arch = 'arm64'
    distro = host.get_fact(LinuxDistribution)

    return {'nproc': nproc,
            'ram': mem,
            'arch': arch,
            'distro': distro}


def show_system_info():
    sys_info = get_system_info()
    logger.warning(f"Installing on: {sys_info['distro']['release_meta']['PRETTY_NAME']} (arch: {sys_info['arch']})")
    logger.warning(f'Host has {sys_info['nproc']} CPUs and {sys_info['ram']/(1024*1024):.1f} Gb RAM')
    return sys_info


def home(username):
    """Return the home folder for the given user."""
    return Path('/root' if username == 'root' else f'/home/{username}')


@deploy('Put SSH key in user ~/.ssh folder')
def put_ssh_key(src, username, keyname=None, ssh_dir=None):
    """Put ssh key in ~/.ssh using provided keyname. Also put associated public key if found."""

    given_ssh_dir = ssh_dir
    ssh_dir = ssh_dir or f'{home(username)}/.ssh'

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
        files.template(src=localpath('files/ssh_config.j2'),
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
    # TODO: we will most certainly call this from a debian/ubuntu system
    #       check it is the case, and use 'adduser' instead, so we don't have
    #       to manually copy the debian bashrc file (which could become outdated at some point)
    if username in host.get_fact(Users):
        # user already exists, do not touch or modify
        return

    server.user(user=username,
                groups=groups,
                shell=shell or '/bin/bash',
                public_keys=public_keys)

    # we need to add these files manually, as `server.user` will not use `adduser`
    # from debian and so those files are not created automatically
    files.put(src=localpath('files/debian_bashrc'),
              dest=f'/home/{username}/.bashrc',
              user=username, group=username)

    files.put(src=localpath('files/debian_profile'),
              dest=f'/home/{username}/.profile',
              user=username, group=username)


@deploy('Create service user')
def create_service_user(username, authorize_login=False):
    if authorize_login:
        shell = '/bin/bash'
    else:
        shell = '/usr/sbin/nologin'

    server.user(user=username,
                ensure_home=False,
                shell=shell)


@deploy('Deploy Debian/Ubuntu base system')
def deploy_debian_base_system(update=True, with_unattended_upgrades=True):
    show_system_info()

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
        'python3', 'build-essential', 'cmake', 'ripgrep', 'fzf',
    ]

    apt.packages(packages=packages)

    server.shell(name='configure vim to be the default editor',
                 commands=['update-alternatives --set editor /usr/bin/vim.basic'])

    # remove default non-root user, it is present by default in some VPS providers
    default_users = [
        'admin',     # gandi
        'debian',    # gandi, debian images, ovh
        'linuxuser', # vultr
    ]

    for user in default_users:
        # we're assuming a debian system, so use this instead of pyinfra generic `server.user(present=False)`
        server.shell(f'deluser --remove-all-files {user}')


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
def configure_firewall(allow_ports=None, authorized_ips=None, reset=False):
    allow_ports = allow_ports or []
    authorized_ips = authorized_ips or []

    apt.packages('ufw')

    # to allow only from certain ip:
    # ufw allow from 192.168.1.10 to any proto tcp port 80
    # ufw allow from 192.168.1.10    # should be sufficient, we just need to clear(allow) the host once, regardless of the ports

    cmds = ['ufw --force reset'] if reset else []
    cmds.extend(['ufw default deny incoming',
                 'ufw default allow outgoing',
                 'ufw allow 22/tcp',  # always allow ssh
                 ])

    ports = {'ssh': '22/tcp',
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

    for ip in authorized_ips:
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
        #        look into using `get_active_user` and check e.g. how `install_uv` does it for inspiration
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
def install_nodejs(major_version=20, with_webpack=False):
    # install recent version of Node
    files.download(src=f'https://deb.nodesource.com/setup_{major_version}.x',
                   dest='/tmp/nodesource_setup.sh',
                   mode='755')
    server.shell(['/tmp/nodesource_setup.sh'])

    apt.packages(['nodejs'])  # NOTE: 'npm' comes with 'nodejs' package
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
