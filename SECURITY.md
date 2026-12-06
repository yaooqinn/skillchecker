# Security policy

## Supported versions

Only the latest release gets fixes. See the
[releases](https://github.com/yaooqinn/skillchecker/releases).

## Report a vulnerability

Report it privately through GitHub:
[open a private report](https://github.com/yaooqinn/skillchecker/security/advisories/new).
Do not open a public issue.

Include the version or commit, the command or action inputs you ran, and a small tree that
shows the problem.

## What the tool reads

skillchecker reads the files under each lint root, the config file, the baseline and host
profiles that the config names, and its own rule data. It does not read your home directory
or any environment variable. It never fetches a URL: schemas cannot use `$ref`, and a rule's
`source` is only printed.

A report that the tool reads or writes outside these files, runs code from the checkout, or
lets lint output run as a CI command is in scope.
