# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.operations import apt, server, files
from pyinfra.facts.server import Arch, Command, LinuxDistribution, Users, Which
from pyinfra.facts.files import File
from pathlib import Path

from .common import localpath, run_as_user_args


def get_system_info():
    nproc = int(host.get_fact(Command, 'nproc'))
    mem = host.get_fact(Command, 'free -k | grep Mem').split()[1]
    mem = int(mem)

    arch = host.get_fact(Arch)
    # TODO: check if this isn't better implemented with deb.DebArch fact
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
    if username in host.get_fact(Users):
        # user already exists, do not touch or modify
        return

    # if we are on a Debian-based system, use debian tools to create the user
    if host.get_fact(LinuxDistribution)['name'].lower() in ('debian', 'ubuntu'):
        server.shell([f'adduser --disabled-password --gecos "" {username}'])
        server.user_authorized_keys(user=username, public_keys=public_keys)
        return

    # otherwise, create user on a non-Debian system
    server.user(user=username,
                groups=groups,
                shell=shell or '/bin/bash',
                public_keys=public_keys)

    # we need to add these files manually, as `server.user` will not use `adduser`
    # from debian and so those files are not created automatically. They come from
    # Debian but apply to any OS that installs bash.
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
def install_rust(username, version=None, profile=None):
    run_as_user = run_as_user_args(username)

    apt.packages('clang')

    # install rust using rustup
    commands = []
    if not host.get_fact(File, f'{home(username)}/.cargo/bin/rustup'):
        profile = f'--profile {profile}' if profile else ''
        commands += ['curl https://sh.rustup.rs -sSf > /tmp/install_rustup.sh',
                     f'sh /tmp/install_rustup.sh {profile} -y']

        if username == 'root':
            # this is actually the best way to do it. If we wanted to install directly in `/usr/local/bin`,
            # then rustup with `CARGO_HOME=/usr/local` would also install stuff in `/usr/local/registry`, etc.
            # and clutter `/usr/local`
            commands += ['ln -s /root/.cargo/bin/cargo /usr/local/bin/cargo',
                         'ln -s /root/.cargo/bin/rustup /usr/local/bin/rustup']

    commands += ['rustup update']

    if version is not None:
        commands += [f'rustup default {version}']

    server.shell(**run_as_user,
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
def install_nodejs(major_version=24, with_webpack=False):
    if host.get_fact(Which, 'node'):
        logger.warning('NodeJS already installed, not updating it')
        return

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
