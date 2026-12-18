#!/usr/bin/env bash

# SPDX-FileCopyrightText: 2026 DigiGaia SCCL
# SPDX-License-Identifier: AGPL-3.0-or-later

for files in "$@"; do
    echo "Adding license header to files: $files"
    git ls-files "$files" | while read file; do
        # Get the year of the first commit for the file, following renames
        FIRST_YEAR=$(git log --follow --date="format:%Y" --format="format:%cd" -- "$file" | tail -1)
        CURRENT_YEAR=$(date +%Y)

        # If the file isn't in git yet, or was created this year
        if [ -z "$FIRST_YEAR" ] || [ "$FIRST_YEAR" = "$CURRENT_YEAR" ]; then
            YEAR_RANGE="$CURRENT_YEAR"
        else
            YEAR_RANGE="${FIRST_YEAR}-${CURRENT_YEAR}"
        fi

        # echo "-- $file --"
        reuse annotate --template=compact --merge-copyrights --year="$YEAR_RANGE" --copyright="DigiGaia SCCL" --license="AGPL-3.0-or-later" "$file"
    done
done
