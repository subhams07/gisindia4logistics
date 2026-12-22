# Security Policy

## Supported versions

Security fixes are applied to the latest code on the default branch. Tags are `v1.0.0` (2026-08-29), `v2.0.0` (2026-11-25), `v2.1.0` (2026-12-02), `v2.2.0` (2026-12-06), `v2.3.0` (2026-12-06), `v2.4.0` (2026-12-06), `v2.5.0` (2026-12-07), `v2.6.0` (2026-12-20) and `v2.6.1` (2026-12-22); tagged and other older commits are not separately supported.

## Reporting a vulnerability

Do not open a public issue containing exploit details, sensitive coordinates, credentials, or personal data.

Use GitHub's **Report a vulnerability** / private security-advisory flow for this repository. If that option is unavailable, open a minimal public issue asking the maintainer to establish a private contact channel; do not include reproduction details in that issue.

Include, where possible:

- affected commit or version;
- affected API, CLI, MCP tool, script, or dataset;
- impact and preconditions;
- minimal reproduction steps;
- suggested mitigation;
- whether the issue is already public.

This is a hobby project maintained in spare time. Reports are read and acted on on a best-effort basis; there is no guaranteed response time.

## Scope

Security-sensitive areas include API/MCP input handling, generated HTML maps, filesystem writes, dependency vulnerabilities, data-source integrity, and accidental publication of restricted or sensitive geospatial attributes.
