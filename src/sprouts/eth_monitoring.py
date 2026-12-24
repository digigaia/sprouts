# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pathlib import Path
import copy
import httpx
import jinja2
import json
import re
import string

from pyinfra import host, state, logger
from pyinfra.api import deploy
from pyinfra.operations import apt, server, files, python, systemd
from pyinfra.facts.files import FindFiles
from pyinfra.facts.systemd import SystemdEnabled

from . import debian, system
from .common import localpath
from .git import find_latest_github_release


def match_name(pattern):
    def valid_asset_regexp(asset):
        return re.search(pattern, asset['name']) is not None
    return valid_asset_regexp


def detect_eth1_service():
    candidates = ['geth', 'reth', 'erigon']

    # detect already installed systemd service
    systemd_services = host.get_fact(SystemdEnabled)
    for eth1 in candidates:
        if systemd_services.get(f'{eth1}.service'):
            logger.warning(f'Found previously installed {eth1.capitalize()} instance')
            return eth1

    # detect if we are about to install one of those but it hasn't been executed yet
    for op_hash in state.ops[host].keys():
        op = state.get_op_meta(op_hash)
        if 'systemd.service' in list(op.names)[0] and 'enabled=True' in op.args:
            for eth1 in candidates:
                if op.args[0] == f'service={eth1}.service':
                    logger.warning(f'About to install {eth1.capitalize()} instance')
                    return eth1

    return None


################################################################################
##                                                                            ##
##   Install Grafana                                                          ##
##                                                                            ##
################################################################################

@deploy('Install Grafana')
def install_grafana(with_unattended_upgrades: bool = True):
    suite = 'stable'
    component = 'main'
    debian.add_apt_repo(name='grafana',
                        keyring_url='https://apt.grafana.com/gpg.key',
                        uri='https://apt.grafana.com',
                        suites=[suite],
                        components=[component])

    if with_unattended_upgrades:
        debian.enable_unattended_upgrades('Grafana', origins_pattern=[f'site=apt.grafana.com,component={component},suite={suite}'])

    apt.update()
    apt.packages('grafana', latest=True)

    systemd.service(service='grafana-server.service',
                    running=True,
                    enabled=True,
                    daemon_reload=True)


def grafana_base_url(admin_password: str):
    return f'http://admin:{admin_password}@{host.data.ssh_hostname}:3000'

GRAFANA_HEADERS = {
    'Accept': 'application/json',
    'Content-Type': 'application/json',
}


################################################################################
##                                                                            ##
##   Download Prometheus and Loki tarballs from Github                        ##
##                                                                            ##
################################################################################

@deploy('Download tarballs from Github')
def download_from_github(with_prometheus=True, with_loki=True):
    """Download all the needed tarballs from Github. They are grouped in a single
    function so we can reuse an `httpx.Client` easily.

    Return a list of filenames corresponding to the tarballs that have been
    downloaded to the `/tmp` folder on the remote host.
    """

    # only download tarballs from github if they are not already present on the remote host
    def valid_file(f):
        f = f['name']
        return ('/' not in f and
                (f.endswith('.tar.gz') or f.endswith('.zip')))

    host_tmp = ({'name': f.removeprefix('/tmp/')} for f in host.get_fact(FindFiles, '/tmp'))
    host_tmp = list(filter(valid_file, host_tmp))
    already_present = []
    tarballs = {}

    with httpx.Client() as client:
        def find_and_download(name, repo, valid_asset=None):
            valid_asset = valid_asset or match_name(f'^{name}.*linux-amd64')
            if already_downloaded := list(filter(valid_asset, host_tmp)):
                assert(len(already_downloaded) == 1)
                basename = already_downloaded[0]['name']
                already_present.append(basename)
            else:
                url, sha256sum = find_latest_github_release(repo, valid_asset, client)
                basename = Path(url).name
                files.download(src=url, dest=f'/tmp/{basename}', sha256sum=sha256sum)
            tarballs[name] = basename

        if with_prometheus:
            find_and_download('prometheus', 'prometheus/prometheus')
            find_and_download('node_exporter', 'prometheus/node_exporter')

        if with_loki:
            find_and_download('loki', 'grafana/loki', match_name('loki-linux-amd64'))

    if already_present:
        logger.warning('The following were already present on the remote host and '
                       'have not been downloaded from Github:')
        for f in already_present:
            logger.warning(f'- {f}')
        logger.warning('If you prefer to download the latest version from Github instead '
                       'please remove them from the remote host beforehand')

    return tarballs


################################################################################
##                                                                            ##
##   Install Prometheus and node_exporter                                     ##
##                                                                            ##
################################################################################

def install_prometheus_dashboards(eth1_service, grafana_admin_password):
    with httpx.Client(base_url=grafana_base_url(grafana_admin_password),
                      headers=GRAFANA_HEADERS) as client:

        # create Prometheus datasource if not present yet
        ds_prometheus_uid = create_datasource(
            client,
            name='Prometheus',
            data={
                'type': 'prometheus',
                'url': 'http://localhost:9090',
                'access': 'proxy',
                'basic_auth': False,
                'isDefault': True
            })

        # import node_exporter dashboard
        # dashboard_url = 'https://grafana.com/api/dashboards/1860/revisions/37/download'
        dashboard_url = ('https://raw.githubusercontent.com/rfmoz/grafana-dashboards/'
                         'master/prometheus/node-exporter-full.json')
        import_dashboard(client,
                         'Node Exporter',
                         httpx.get(dashboard_url).raise_for_status().text,
                         {
                             'DS_PROMETHEUS': ds_prometheus_uid
                         })

        # import eth1 dashboard (Geth/Reth)
        if eth1_service == 'geth':
            import_dashboard(client,
                             'Geth',
                             open(localpath('files/Geth-Cancun-Prometheus.json')).read(),
                             {
                                 'DS_VICTORIAMETRICS': ds_prometheus_uid
                             })

        elif eth1_service == 'reth':
            dashboard_url = ('https://raw.githubusercontent.com/paradigmxyz/reth/'
                             'main/etc/grafana/dashboards/overview.json')
            import_dashboard(client,
                             'Reth',
                             httpx.get(dashboard_url).raise_for_status().text,
                             {
                                 'DS_PROMETHEUS': ds_prometheus_uid,
                                 'DS_EXPRESSION': '__expr__',
                                 'VAR_INSTANCE_LABEL': 'job',
                             })

        # import lighthouse dashboard
        dashboard_url = ('https://raw.githubusercontent.com/sigp/lighthouse-metrics/'
                         'master/dashboards/Summary.json')
        import_dashboard(client,
                         'Lighthouse',
                         (httpx.get(dashboard_url).raise_for_status().text
                          .replace('"title": "Summary"', '"title": "Lighthouse"')),
                         {
                             'DS_PROMETHEUS': ds_prometheus_uid
                         })


@deploy('Install Prometheus')
def install_prometheus(tarballs, eth1_service, grafana_admin_password):
    system.create_service_user('prometheus')
    system.create_service_user('node_exporter')

    files.directory('/etc/prometheus', user='prometheus', group='prometheus')
    files.directory('/var/lib/prometheus', user='prometheus', group='prometheus')

    # install Prometheus
    systemd.service('prometheus.service', running=False)

    basename = tarballs['prometheus']
    promdir = basename.removesuffix('.tar.gz')

    server.shell([f'tar xvf {basename} --no-same-owner',
                  f'install {promdir}/prometheus /usr/local/bin/',
                  f'install {promdir}/promtool /usr/local/bin/'],
                 _chdir='/tmp')

    files.template(src=localpath('templates/prometheus.yml.j2'),
                   dest='/etc/prometheus/prometheus.yml',
                   user='prometheus',
                   group='prometheus',
                   eth1_service=eth1_service)

    files.template(src=localpath('templates/systemd_networkservice.j2'),
                   dest='/etc/systemd/system/prometheus.service',
                   description='Prometheus',
                   username='prometheus',
                   cmd=('/usr/local/bin/prometheus'
                        ' --config.file /etc/prometheus/prometheus.yml'
                        ' --storage.tsdb.path /var/lib/prometheus/'))

    systemd.service(service='prometheus.service',
                    running=True,
                    restarted=True,
                    enabled=True,
                    daemon_reload=True)

    # install node_exporter
    systemd.service('node_exporter.service', running=False)

    basename = tarballs['node_exporter']
    nodexdir = basename.removesuffix('.tar.gz')

    server.shell([f'tar xvf {basename} --no-same-owner',
                  f'install {nodexdir}/node_exporter /usr/local/bin/'],
                 _chdir='/tmp')

    files.template(src=localpath('templates/systemd_networkservice.j2'),
                   dest='/etc/systemd/system/node_exporter.service',
                   description='Prometheus Node Exporter',
                   username='node_exporter',
                   cmd='/usr/local/bin/node_exporter')

    systemd.service(service='node_exporter.service',
                    running=True,
                    restarted=True,
                    enabled=True,
                    daemon_reload=True)

    # install dashboards
    python.call(name='Install Prometheus dashboards',
                function=lambda: install_prometheus_dashboards(eth1_service, grafana_admin_password))


################################################################################
##                                                                            ##
##   Install Loki/alloy                                                       ##
##                                                                            ##
################################################################################

def install_loki_dashboard(eth1_service, grafana_admin_password):
    with httpx.Client(base_url=grafana_base_url(grafana_admin_password),
                      headers=GRAFANA_HEADERS) as client:

        # create Loki datasource if not present yet
        ds_loki_uid = create_datasource(client,
                                        'Loki',
                                        data={
                                            'name': 'Loki',
                                            'type': 'loki',
                                            'url': 'http://localhost:3100',
                                            'access': 'proxy',
                                            'basic_auth': False
                                        })

        ds_prometheus_uid = client.get('/api/datasources/name/Prometheus').json()['uid']

        # import dashboard if not present yet
        t = jinja2.Template(open(localpath('templates/LokiDashboard.json.j2')).read())
        import_dashboard(client,
                         'Loki/alloy',
                         t.render(eth1_service=eth1_service,
                                  ds_loki_uid=ds_loki_uid,
                                  ds_prometheus_uid=ds_prometheus_uid))


@deploy('Install Loki')
def install_loki(tarballs, eth1_service, grafana_admin_password):
    system.create_service_user('loki', authorize_login=False)
    system.create_service_user('alloy', authorize_login=False)

    apt.packages('unzip')

    # install loki
    systemd.service('loki.service', running=False)

    basename = tarballs['loki']

    files.put(src=localpath('files/loki_config.yml'),
              dest='/etc/loki/config.yml')

    server.shell([f'unzip -uo {basename}',
                  'install --owner=loki --group=loki --mode=744 loki-linux-amd64 /usr/local/bin/loki',
                  'chown -R loki:loki /etc/loki'],
                 _chdir='/tmp')

    files.template(src=localpath('templates/systemd_networkservice.j2'),
                   dest='/etc/systemd/system/loki.service',
                   description='Loki service',
                   username='loki',
                   cmd='/usr/local/bin/loki -config.file /etc/loki/config.yml')

    systemd.service(service='loki.service',
                    running=True,
                    restarted=True,
                    enabled=True,
                    daemon_reload=True)

    # install alloy
    systemd.service('alloy.service', running=False)
    apt.packages('alloy')

    files.put(src=localpath('files/config.alloy'),
              dest='/etc/alloy/config.alloy')

    systemd.service(service='alloy.service',
                    running=True,
                    restarted=True,
                    enabled=True,
                    daemon_reload=True)

    python.call(name='Install Loki dashboard',
                function=lambda: install_loki_dashboard(eth1_service, grafana_admin_password))


################################################################################
##                                                                            ##
##   Helper functions                                                         ##
##                                                                            ##
################################################################################


def create_datasource(client, name, data):
    """Create datasource if not present yet and return its UID."""

    r = client.get(f'/api/datasources/name/{name}')
    if r.status_code == 200:
        logger.warning(f'{name} data source already present. Leaving as is...')

    elif r.status_code == 404:
        data = copy.copy(data)
        data['name'] = name

        r = client.post('/api/datasources', json=data)
        r.raise_for_status()

        # fetching newly created datasource data
        # note: the lifetime of `r` spills over intentionally
        r = client.get(f'/api/datasources/name/{name}')

    else:
        r.raise_for_status()

    return r.json()['uid']


def import_dashboard(client, name, dashboard_text, vars=None):
    vars = vars or {}

    # note: cannot use Jinja templating here as dashboard use ${} syntax
    #       to substitute variables, not {{ }}
    dashboard_tmpl = string.Template(dashboard_text)
    dashboard = json.loads(dashboard_tmpl.safe_substitute(vars))
    dashboard_uid = dashboard['uid']

    r = client.get(f'/api/dashboards/uid/{dashboard_uid}')
    if r.status_code == 200:
        logger.warning(f'{name} dashboard already present. Leaving as is...')

    elif r.status_code == 404:
        dashboard['id'] = None  # to create a new dashboard

        r = client.post('/api/dashboards/db',
                        json={
                            'dashboard': dashboard,
                            'message': 'Initial import'
                        })

        r.raise_for_status()

    else:
        r.raise_for_status()
