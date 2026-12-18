#!/usr/bin/env bash

# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

scripts/license_files.sh README.md .gitignore pyproject.toml
scripts/license_files.sh sprouts/*.py
for f in 404.html doge404.css loki_config.yml ssh_config.j2; do
    scripts/license_files.sh "sprouts/files/$f"
done
scripts/license_files.sh sprouts/templates/*.j2
