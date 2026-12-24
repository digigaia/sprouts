# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from io import StringIO
import secrets

from pyinfra import host
from pyinfra.facts.files import File
from pyinfra.operations import files


def create_jwt_token(filename, token=None, nbytes=32, force=False):
    """Create a cryptographic token with a size of the given number of bytes
    and write it in the given filename, as hexadecimal.

    Do not overwrite file if already present, unless force=True"""

    template = StringIO("""{{ content }}""")

    if force or not host.get_fact(File, filename):
        # get the specified JWT token content or generate a random one if not available
        jwt_token = token or secrets.token_hex(nbytes)
        files.template(
            name="Create JWT token for EL <-> CL communication",
            src=template,
            dest=filename,
            content=jwt_token
        )
