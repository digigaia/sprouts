# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from pyinfra import logger
from pyinfra.api import deploy
from pyinfra.operations import git, server
from pathlib import Path
import httpx

from .common import run_as_user_args


@deploy('Configure global values for git user')
def config_git_user(username, git_name, git_email):
    """Configure git to use the given user name and email address.

    This is needed before you can commit anything (or apply a patch)."""

    run_as_user = run_as_user_args(username)

    git.config(**run_as_user,
               name=f'Setting git user name for {username} to {git_name}',
               key='user.name',
               value=git_name)

    git.config(**run_as_user,
               name=f'Setting git user email for {username} to {git_email}',
               key='user.email',
               value=git_email)


def checkout_git_repo(src, dest, user=None, branch=None, tag=None, ssh_key=None, with_submodules=False, **kwargs):
    # TODO: pyinfra `git.repo` operation has support for tags since 3.4
    #       investigate if we can replace our code with it
    if branch is not None and tag is not None:
        raise ValueError('You can only specify one of `branch` and `tag`')

    run_as_user = run_as_user_args(user) if user else {}

    if not ssh_key:
        env = {}
    else:
        if not isinstance(ssh_key, list):
            ssh_key = [ssh_key]
        # note: `-o IdentitiesOnly=yes` prevents SSH from attempting other loaded agent keys first
        ssh_keys = ' '.join(f'-i "~/.ssh/{key}"' for key in ssh_key)
        env = {'GIT_SSH_COMMAND': f'ssh -o StrictHostKeyChecking=no -o IdentitiesOnly=yes {ssh_keys}'}

    if tag:
        kwargs['pull'] = False  # do not try to pull if we are on a detached HEAD

    if with_submodules:
        kwargs['update_submodules'] = True
        kwargs['recursive_submodules'] = True

    git.repo(**run_as_user, src=src, dest=dest, branch=branch, _env=env, **kwargs)

    if tag:
        # we didn't pull anything, so we still need to fetch to make sure we are up-to-date
        server.shell(**run_as_user, _chdir=dest,
                     commands=['git fetch --all --tags --prune',
                               f'git checkout {tag}'])


def find_latest_github_tag(repo, client=None, raise_on_error=True):
    """Find the git tag for the latest github release for the given repo.

    :param repo: the "<user>/<reponame>" qualified repository name on github
    :type repo: str
    :param client: an instance of `httpx.Client` to use for the connection. Optional but recommended.
    :param raise_on_error: if an error happened: if True, raise an Exception, otherwise return False
    :return: the git tag for the latest github release
    """
    client = client or httpx  # use default `httpx.get` connection if no client is provided

    try:
        r = client.get(f'https://api.github.com/repos/{repo}/releases/latest').json()
        return r['tag_name']
    except Exception:
        if raise_on_error:
            raise
        else:
            return None


def find_latest_github_release(repo, valid_asset, client=None):
    """Find a list of github releases for the given repo matching the @c valid_asset
    criterion.

    :param repo: the "<user>/<reponame>" qualified repository name on github
    :type repo: str
    :param valid_asset: a lambda function taking an asset filename and returning whether it is a valid candidate for the release we are looking for
    :param client: an instance of `httpx.Client` to use for the connection. Optional but recommended.
    :return: the first asset on the latest github release that satisfies the given constraints. It is returned as a tuple (url, sha256sum)
    """
    client = client or httpx  # use default `httpx.get` connection if no client is provided

    r = client.get(f'https://api.github.com/repos/{repo}/releases/latest').json()

    assets = list(filter(valid_asset, r['assets']))

    if not assets:
        raise RuntimeError(f'Could not find a valid asset for latest release of {repo} on github...')

    if len(assets) > 1:
        logger.warning('Found more than 1 valid asset; picking first one of:')
        for asset in assets:
            logger.warning('- ' + asset['name'])

    url = assets[0]['browser_download_url']

    logger.info(f'Found latest release of {repo} {r["name"]}: {url}')

    # TODO: check this for getting releases checksums:
    #       https://github.blog/changelog/2025-06-03-releases-now-expose-digests-for-release-assets/
    try:
        def valid_checksum_file(asset):
            name = asset['name'].lower()
            return 'sha256' in name or 'checksums' in name

        sha256sums_file = [asset for asset in r['assets']
                           if valid_checksum_file(asset)][0]['browser_download_url']
    except IndexError:
        logger.error(f'Could not find sha256 sums file for latest release of {repo}')
        return url, None

    basename = Path(url).name
    for line in client.get(sha256sums_file, follow_redirects=True).text.splitlines():
        sha256, filename = line.split()
        if filename == basename:
            sha256sum = sha256
            logger.debug(f'Found sha256 sum for file {basename}: {sha256sum}')
            break
    else:
        logger.error(f'Did not find sha256 sum for file: {basename}')
        sha256sum = None

    return url, sha256sum
