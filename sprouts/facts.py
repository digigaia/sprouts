# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra.api import FactBase
import json


class Firewall(FactBase):
    """
    Returns a description of the firewall status.
    """

    command = '/usr/sbin/ufw status || true'

    def process(self, output):
        # remove trailing empty lines
        while not output[-1]:
            output = output[:-1]

        return {'status': output[0][len('Status: '):],
                'rules': output[4:]}


class DockerImages(FactBase):
    """Return a list of docker images present on the system."""

    command = 'docker images --format "{{json .}}" || true'

    def process(self, output):
        return [json.loads(line) for line in output]


class UvTools(FactBase):
    """Return a list of tools that have been installed with `uv tool` for a given user."""

    requires_command = 'uv'

    def command(self, user=None):
        cmd = 'uv tool list'
        if user:
            return f'runuser -u "{user}" -- {cmd}'
        else:
            return cmd

    def default(self):
        return []

    def process(self, output):
        result = []
        package, version, apps = None, None, []
        def add_package():
            if package is not None:
                # add previously completed package/apps
                result.append({
                    'package': package,
                    'version': version,
                    'apps': apps
                })

        for line in output:
            if line.startswith('- '):
                apps.append(line[2:])
            else:
                add_package()
                package, version = line.split()
                version = version[1:]  # drop the leading 'v' for version
                apps = []

        add_package()  # add last parsed package

        return result
