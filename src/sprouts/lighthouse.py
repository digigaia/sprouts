# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from __future__ import annotations

from typing import Literal, Optional

from pydantic import model_validator
from pyinfra import host, logger
from pyinfra.operations import apt, server, files, systemd, python
from pyinfra.facts.files import File
from pyinfra.facts.systemd import SystemdStatus
from pyinfra.api import deploy

from .common import StrictModel, localpath, run_as_user_args
from .git import checkout_git_repo
from .system import home, create_service_user


beacon_user = 'lighthousebeacon'
validator_user = 'lighthousevalidator'
datadir = '/var/lib/lighthouse'
poap_str = ''  # see: https://beaconcha.in/poap

# FIXME: review usefulness of `allow_siren_connection` option.
#        worst case it needs to be in the beacon config, not just the validator one.


################################################################################
##                                                                            ##
##   Config object                                                            ##
##                                                                            ##
################################################################################


class ValidatorConfig(StrictModel):
    beacon_endpoints: str | list[str] = ['http://127.0.0.1:5052']
    validator_keys: Optional[str] = None
    enable_doppelganger_protection: bool = True
    allow_siren_connection: bool = False
    mev_boost_relay: Optional[str] = None


class Config(StrictModel):
    user: str  # user that will compile Lighthouse
    src_dir: Optional[str] = None  # folder where the code will be checked out and compiled. If not specified, defaults to user's home dir.

    chain: Literal['mainnet', 'sepolia', 'hoodi']
    build_profile: Literal['release', 'maxperf']
    git_branch: Optional[str] = None
    git_tag: Optional[str] = None
    bootstrap_url: Optional[str] = None
    jwt_token_path: str = '/var/lib/ethereum/jwttoken'
    validator: Optional[ValidatorConfig] = None

    @model_validator(mode='after')
    def additional_validation(self) -> Config:
        if self.git_tag and self.git_branch:
            raise ValueError('Cannot specify both `git_branch` and `git_tag` at the same time')
        if not self.git_tag and not self.git_branch:
            self.git_branch = 'stable'
        if not self.src_dir:
            self.src_dir = self.src_dir or f'{home(self.user)}/lighthouse'
        return self


class DeploySteps(StrictModel):
    compile: bool = True
    deploy_beacon: bool = True
    deploy_validator: bool = False
    install_systemd_units: bool = True


################################################################################
##                                                                            ##
##   compile Lighthouse                                                       ##
##                                                                            ##
################################################################################

@deploy('Compile Lighthouse')
def compile(cfg: Config):
    apt.packages(['libclang-dev', 'protobuf-compiler'])

    gitref = f'branch: {cfg.git_branch}' if cfg.git_branch else f'tag: {cfg.git_tag}'
    logger.warning(f'Will compile Lighthouse on {gitref}')
    checkout_git_repo(user=cfg.user,
                      src='https://github.com/sigp/lighthouse.git',
                      dest=cfg.src_dir,
                      branch=cfg.git_branch, tag=cfg.git_tag)

    if cfg.build_profile == 'maxperf':
        env = dict(PROFILE='maxperf',
                   RUSTFLAGS='-C target-cpu=native')
    elif cfg.build_profile == 'release':
        env = {}
    else:
        raise ValueError(f'Invalid build profile: {cfg.build_profile}')

    server.shell(**run_as_user_args(cfg.user),
                 name=f'Building Lighthouse - profile: {cfg.build_profile}',
                 commands=['make'],
                 _env=env,
                 _chdir='~/lighthouse')


@deploy('Install Lighthouse binary')
def install(cfg: Config):
    # install binary
    server.shell(commands=[f'install {cfg.src_dir}/target/{cfg.build_profile}/lighthouse /usr/local/bin/'])


################################################################################
##                                                                            ##
##   deploy beacon                                                            ##
##                                                                            ##
################################################################################

def setup_beacon_service(cfg: Config):
    files.directory(f'{datadir}/beacon', user=beacon_user, group=beacon_user)

    opts = [f'--network {cfg.chain}',
            f'--datadir {datadir}/beacon',
            '--execution-endpoint http://localhost:8551',
            f'--execution-jwt {cfg.jwt_token_path}',
            '--http',
            '--metrics']

    if cfg.bootstrap_url:
        # see list of publicly available checkpoints here:
        # https://eth-clients.github.io/checkpoint-sync-endpoints/
        opts += [f'--checkpoint-sync-url={cfg.bootstrap_url}']

    if val_cfg := cfg.validator:
        if val_cfg.mev_boost_relay:
            opts += [f'--builder {val_cfg.mev_boost_relay}']

        if val_cfg.allow_siren_connection:
            opts += ['--http-address=0.0.0.0',
                     '--gui']

    files.template(src=localpath('templates/systemd_networkservice.j2'),
                   dest='/etc/systemd/system/lighthousebeacon.service',
                   description='Lighthouse beacon node',
                   username=beacon_user,
                   cmd=f'/usr/local/bin/lighthouse beacon_node {" ".join(opts)}')


@deploy('Deploy beacon node')
def deploy_beacon(cfg: Config, install_systemd_units=True):
    create_service_user(beacon_user)
    files.directory(datadir)

    # NOTE: do not create JWT here, we might overwrite the one from Geth/Reth.
    #       let Geth/Reth do it (or another eth1 client)!

    # setup beacon node service
    if install_systemd_units:
        setup_beacon_service(cfg)


################################################################################
##                                                                            ##
##   deploy validator                                                         ##
##                                                                            ##
################################################################################

def setup_validator_service(cfg: Config):
    if not cfg.validator:
        raise ValueError('Trying to setup validator but no config has been set')

    files.directory(f'{datadir}/validators', user=validator_user, group=validator_user)

    opts = [f'--network {cfg.chain}',
            '--datadir', datadir,
            '--beacon-nodes', ','.join(cfg.validator.beacon_endpoints)]

    if cfg.validator.enable_doppelganger_protection:
        opts += ['--enable-doppelganger-protection']

    if poap_str:
        opts += ['--graffiti', poap_str]

    if cfg.validator.mev_boost_relay:
        opts += ['--builder-proposals']

    if cfg.validator.allow_siren_connection:
        opts += ['--http',
                 '--http-address', '0.0.0.0',
                 '--http-allow-origin', '"*"',
                 '--unencrypted-http-transport']

    files.template(src=localpath('templates/systemd_networkservice.j2'),
                   dest='/etc/systemd/system/lighthousevalidator.service',
                   description='Lighthouse validator client',
                   username=validator_user,
                   cmd=f'/usr/local/bin/lighthouse validator_client {" ".join(opts)}')


@deploy('Deploy validator')
def deploy_validator(cfg: Config, install_systemd_units=True):
    create_service_user(validator_user)

    # do not import account keys automatically, do it manually
    # ask Nico if necessary for code that does this
    # import_validator_keys(cfg)

    # setup validator node service
    if install_systemd_units:
        setup_validator_service(cfg)


################################################################################
##                                                                            ##
##   execution of the main steps                                              ##
##                                                                            ##
################################################################################

@deploy('Deploy Lighthouse')
def deploy_lighthouse(cfg: Config, steps: DeploySteps):
    # save initial install and systemd services state
    first_time = not host.get_fact(File, '/usr/local/bin/lighthouse')
    beacon_running = host.get_fact(SystemdStatus).get('lighthousebeacon.service')
    validator_running = host.get_fact(SystemdStatus).get('lighthousevalidator.service')
    logger.warning(f'Beacon running: {beacon_running} - validator running: {validator_running}')

    # compile the `lighthouse` binary
    if steps.compile:
        compile(cfg)
    else:
        logger.warning('Not compiling Lighthouse')

    # stop systemd services before copying new binary
    systemd.service('lighthousebeacon.service', running=False)
    systemd.service('lighthousevalidator.service', running=False)

    # install `lighthouse` binary
    install(cfg)

    # install Lighthouse beacon service
    if steps.deploy_beacon:
        logger.warning('Will deploy Lighthouse beacon')
        deploy_beacon(cfg, install_systemd_units=steps.install_systemd_units)

        if steps.install_systemd_units:
            # restart service only if it was running before, or if it is the first time we install it
            systemd.service(service='lighthousebeacon.service',
                            running=beacon_running or first_time,
                            restarted=beacon_running or first_time,
                            enabled=True,
                            daemon_reload=True)

    # install Lighthouse validator service
    if steps.deploy_validator:
        logger.warning('Will deploy Lighthouse validator')
        deploy_validator(cfg, install_systemd_units=steps.install_systemd_units)

        if steps.install_systemd_units:
            # restart service only if it was running before, or if it is the first time we install it
            systemd.service(service='lighthousevalidator.service',
                            running=validator_running or first_time,
                            restarted=validator_running or first_time,
                            enabled=True,
                            daemon_reload=True)

    # make sure to restore systemd services in the state they were before even if we didn't
    # touch them on this pyinfra run
    if beacon_running:
        systemd.service('lighthousebeacon.service', running=True)
    if validator_running:
        systemd.service('lighthousevalidator.service', running=True)

    # show warning about Siren and firewall
    if cfg.validator and cfg.validator.allow_siren_connection:
        def show_siren_warning():
            logger.warning('='*120)
            logger.warning('!! WARNING !!')
            logger.warning('Beacon and validator services have been setup to allow Siren to connect.')
            logger.warning('Please ensure that your firewall is properly setup so that it will '
                           'not allow unwanted connections')
            logger.warning('='*120)

        python.call(show_siren_warning)
