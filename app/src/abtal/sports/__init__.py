"""The sports kernel (ADR-001): plug-in contracts, the registry, and helpers plug-ins build on.

- ``contracts``: the SportPlugin and SourcePlugin protocols (version 1) and the data they exchange.
- ``registry``: discovery through entry points, and the start-up checks.
- ``schemas``: JSON Schema checks and validation, CSV rows into payloads.
- ``ranking``: standard competition ranking and calendar-year seasons.
- ``testkit``: the fixtures each plug-in ships for the shared contract suite.

The kernel is pure: no database, no web framework, no message broker (import-linter checks it).
"""
