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

`skillchecker lint` reads the files under each lint root, the config file, the baseline and
host profiles that the config names, and its own rule data. It does not read your home
directory or any environment variable. It never fetches a URL: schemas cannot use `$ref`, and
a rule's `source` URL is only parsed and printed. A `source` that cites a file by its path is
looked up, not read: when the config or host profile is in the lint root, a path that leaves
the root, is rooted or names a drive or a network share is refused from its text, and the
lookup does not follow a link.

`skillchecker eval trigger` reads the two skills directories, the request file, the Hermes
repository given by `--hermes-src` (through git, objects only), and the key variables of the
endpoints its routers use. It runs Hermes's scanner under `--hermes-python` with an empty
environment, and sends each request with the rendered skill index to those endpoints. It
writes only the run directory and the `--log` file, which must be outside `--trusted-root`.

`skillchecker security --judge` (preview) reads each `SKILL.md` under its path and the key
variable of the judge's endpoint, and sends each `SKILL.md` whole to that endpoint. An endpoint
whose host is not loopback needs `--allow-remote`. A loopback URL is local transport, not local
inference: for skills that must not leave the machine, run a server you control that runs the
model itself. It writes only the run directory and the `--log` file, which must be outside
`--trusted-root`.

A report that the tool reads or writes outside these files, runs code from the checkout,
sends a key anywhere but its endpoint, sends a skill to an endpoint that is not loopback
without `--allow-remote`, or lets its output run as a CI command is in scope.
