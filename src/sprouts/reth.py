# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from typing import Literal, Optional

from pydantic import model_validator
from pyinfra import host, logger
from pyinfra.api import deploy
from pyinfra.facts.files import Directory
from pyinfra.operations import apt, files, server, systemd

from .common import StrictModel, localpath, run_as_user_args
from .debian import add_llvm_repo
from .ethereum import create_jwt_token
from .git import checkout_git_repo
from .system import home

# NOTE: these variables could be made fully configurable but in order not to "overload"
#       the `Config` object they are kept here. If needed they can be moved to `Config`
eth1_user = 'reth'
datadir = '/var/lib/reth'
logdir = '/var/log/reth'


################################################################################
##                                                                            ##
##   Config object                                                            ##
##                                                                            ##
################################################################################

class Config(StrictModel):
    user: str  # user that will compile Reth
    src_dir: Optional[str] = None  # folder where the code will be checked out and compiled. If not specified, defaults to a 'reth/' folder in user's home dir.

    eth_user: str  # user that will run the ethereum execution engine

    chain: Literal['mainnet', 'sepolia', 'hoodi']
    build_profile: Literal['release', 'maxperf']
    git_branch: Optional[str] = None
    git_tag: Optional[str] = None
    jwt_token_path: str = '/var/lib/ethereum/jwttoken'
    install_systemd_units: bool = True

    @model_validator(mode='after')
    def additional_validation(self) -> Config:
        if self.git_tag and self.git_branch:
            raise ValueError('Cannot specify both `git_branch` and `git_tag` at the same time')
        if not self.git_tag and not self.git_branch:
            self.git_branch = 'main'
        if not self.src_dir:
            self.src_dir = self.src_dir or f'{home(self.user)}/reth'
        return self


################################################################################
##                                                                            ##
##   Install required dependencies                                            ##
##                                                                            ##
################################################################################

# new Reth depends on latest llvm-sys (on 2026-07), which depends on LLVM 22
# Reth 2.9.0 depends on llvm-sys -> LLVM 23 (2026-10-28)
LLVM_VERSION = 23

def prepare(cfg: Config):
    if cfg.build_profile != 'maxperf':
        return

    # the following is only needed when building in 'maxperf' profile
    # TODO: check that we can't already get the required LLVM version from
    #       the distribution's default package repo
    add_llvm_repo(llvm_version=LLVM_VERSION)
    apt.update()

    apt.packages([
        'm4',
        f'llvm-{LLVM_VERSION}-dev',
        f'libpolly-{LLVM_VERSION}-dev'
    ])


################################################################################
##                                                                            ##
##   Compile Reth                                                             ##
##                                                                            ##
################################################################################

@deploy('Build Reth Ethereum client')
def compile(cfg: Config):
    gitref = f'branch: {cfg.git_branch}' if cfg.git_branch else f'tag: {cfg.git_tag}'
    logger.warning(f'Will compile Reth on {gitref}')
    checkout_git_repo(user=cfg.user,
                      src='https://github.com/paradigmxyz/reth.git',
                      dest=cfg.src_dir,
                      branch=cfg.git_branch, tag=cfg.git_tag)

    if cfg.build_profile == 'maxperf':
        # optimized build, see: https://reth.rs/installation/source.html
        cmd = 'cargo build --profile maxperf'
        env = {'RUSTFLAGS': '-C target-cpu=native',
               f'LLVM_SYS_{LLVM_VERSION}1_PREFIX': f'/usr/lib/llvm-{LLVM_VERSION}'}

    elif cfg.build_profile == 'release':
        cmd = 'cargo build --release'
        env = {}

    server.shell(**run_as_user_args(cfg.user),
                 commands=[cmd],
                 _env=env,
                 _chdir=cfg.src_dir)


################################################################################
##                                                                            ##
##   Install Reth binary and/or systemd service                               ##
##                                                                            ##
################################################################################

@deploy('Install Reth Ethereum client')
def install(cfg: Config):
    eth1_options = ' '.join([
        '--minimal',  # no need for a full or archive node, better disk usage (introduced in Reth 2.0)
        f'--chain {cfg.chain}',
        f'--log.journald --log.file.directory {logdir}',
    ])
    monitoring_options = '--metrics localhost:6060'

    systemd.service('reth.service', running=False)

    # install binary (need to be previously built)
    server.shell(commands=[f'install {cfg.src_dir}/target/{cfg.build_profile}/reth /usr/local/bin/'])

    # create JWT token to be used for authentication between
    # consensus layer (Lighthouse) and execution layer (Reth)
    create_jwt_token(filename=cfg.jwt_token_path)

    # check if this is the first time we launch reth by checking for the absence of the data dir
    first_time = not host.get_fact(Directory, datadir)

    # create needed directories with proper permissions so our 'reth' user can write to them
    files.directory(datadir, user=eth1_user, group=eth1_user)
    files.directory(logdir, user=eth1_user, group=eth1_user)

    # download snapshot if this is the first time we launch reth
    if first_time and cfg.chain == 'mainnet':
        logger.warning('First launch of Reth, will try to download a snapshot')
        cmd = f'/usr/local/bin/reth download --resumable --datadir={datadir} {eth1_options}'
        # note: use `runuser` directly as we can't login as the eth1 user since it doesn't have a home folder
        server.shell(commands=[f'runuser -u {eth1_user} -- {cmd}'])

    # install systemd service
    if cfg.install_systemd_units:
        cl_options = (f'--authrpc.jwtsecret={cfg.jwt_token_path}'
                      # ' --authrpc.vhosts="*"'  # not necessary, 'localhost' is default value
                      )

        files.template(src=localpath('templates/systemd_networkservice.j2'),
                       dest='/etc/systemd/system/reth.service',
                       description='Reth client',
                       username=eth1_user,
                       cmd=f'/usr/local/bin/reth node --datadir={datadir} {eth1_options} {cl_options} {monitoring_options}')

        systemd.service(service='reth.service',
                        running=True,
                        restarted=True,
                        enabled=True,
                        daemon_reload=True)
