# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

from time import strftime

from pyinfra import logger
from pyinfra.api.util import log_operation_start as log_operation_start_orig
import pyinfra.api.util


LOG_OPERATION_START_TIME = True

if LOG_OPERATION_START_TIME:
    # monkey-patch `log_operation_start` to add the time of the operation
    def log_operation_start(*args, **kwargs):
        log_operation_start_orig(*args, **kwargs)
        logger.info(strftime("%a, %d %b %Y %H:%M:%S %z"))

    pyinfra.api.util.log_operation_start = log_operation_start
    # also monkey-patch the places that have already imported that function
    pyinfra.api.operation.log_operation_start = log_operation_start
    pyinfra.api.operations.log_operation_start = log_operation_start
