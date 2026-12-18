<!--
SPDX-FileCopyrightText: 2026 DigiGaia SCCL
SPDX-License-Identifier: AGPL-3.0-or-later
-->

# Sprouts - Pyinfra operations

This repository contains a bunch of useful deploys and operations for Pyinfra.

**TODO:** make list of available deploys here


# TODO

- decide on a way to pass configuration to the deploys. Possible solutions:
  - use the host data dict
    *pyinfra "native" solution, but discoverability of the options is not good, ie: we don't know which options we can use*
  - pass a config object somehow
    *we could define a schema and use validation*
  - pass all parameters directly as function arguments
    *more explicit but signatures might get unwieldy and calling deploys would/could look ugly*

  Maybe starting with option 3. is better at the beginning, as moving from 3 to 1 or 2 is easy and we will not
  lose/forget any parameters in the transition. Explicit is better than implicit.

  That also takes all the configuration management out of the `sprouts` repo to where it should actually be handled


- make sure we properly use paths to local files:
  we need to use the `common.localpath()` function to access files in this repo, this allows other deploys
  that call these functions to get the correct path (ie: inside this folder, not relative to the calling script)
