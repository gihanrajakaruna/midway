# Security

Midway handles credentials, approvals and merges on its principal's behalf, so security reports are welcome and taken seriously.

## Reporting a vulnerability

Please report it privately through GitHub's **Report a vulnerability** button on the repository's Security tab, not in a public issue. Include what you found, how to reproduce it and what it could lead to.

You can expect an acknowledgement within a few days and a fix or a plan as soon as the issue is understood. You will be credited in the release notes unless you would rather not be.

## Supported versions

Fixes are made on the latest release.

## Design principles

- Secrets live in the system keychain and are never written to the ontology, a file or a command line.
- The setup page listens on 127.0.0.1 only and refuses requests from other origins.
- Refresh jobs run with read-only access to the tools they read.
- Approvals and merges act only on a specific reviewed commit.
