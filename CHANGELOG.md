# CHANGELOG

<!-- version list -->

## v0.1.0 (2026-12-20)

### Chores

- Project scaffold, settings and MIT license
  ([`b65d1a3`](https://github.com/Stupidoodle/peerbus/commit/b65d1a388cb7bc64d5c5af4f39218c679a454214))

### Continuous Integration

- Cut versions, changelog and GitHub Releases on every push to main
  ([`456d439`](https://github.com/Stupidoodle/peerbus/commit/456d439e0c6976aa2c4f9004bd244f20e4c08303))

- Pin setup-uv to v10.4.2, which has no floating major tag
  ([`7ef59bf`](https://github.com/Stupidoodle/peerbus/commit/7ef59bf9532831501c34f6a6bdea9b65c3b7c1d8))

- Release to PyPI and npm with trusted publishing
  ([`983ad65`](https://github.com/Stupidoodle/peerbus/commit/983ad6511dd458c3ecc70de0c434923761d59899))

### Documentation

- MCP registry ownership marker
  ([`3e750ec`](https://github.com/Stupidoodle/peerbus/commit/3e750ec20e9e6929b97b568d3144d380e4044c19))

- README with install, comparison and how it works
  ([`92f78a9`](https://github.com/Stupidoodle/peerbus/commit/92f78a95c7699763894cedb1e0bea145ecee5bdd))

### Features

- **cli**: Send, listen, rename, tail, peers and the wake hook
  ([`b7679ab`](https://github.com/Stupidoodle/peerbus/commit/b7679ab1854eef33d1fbb82ff1f197f0fcec6dd6))

- **client**: HTTP and SSE client that starts the daemon on demand
  ([`13c2cf9`](https://github.com/Stupidoodle/peerbus/commit/13c2cf9ee5c67f401c055759a771d3e9faa77589))

- **daemon**: JSON API, one SSE wake stream per peer, local-only guard
  ([`084c66b`](https://github.com/Stupidoodle/peerbus/commit/084c66bf4a9603a1bda5bb9620e9c17d2ff6e382))

- **detect**: Find the harness, the session name and live channels
  ([`bdad3d8`](https://github.com/Stupidoodle/peerbus/commit/bdad3d81a51154fb6e7493cc4fe0a7b8aad5685a))

- **identity**: One bus name per session, released when it ends
  ([`a96d66d`](https://github.com/Stupidoodle/peerbus/commit/a96d66d72581dc578e259d95a9df5f712c6c51f1))

- **mcp**: Stdio MCP server with Claude Code channel push
  ([`9d258b7`](https://github.com/Stupidoodle/peerbus/commit/9d258b7bfd7fc8728715494bf45874fd9a1fb021))

- **npm**: Npx shim that runs the matching release through uvx
  ([`ff5252f`](https://github.com/Stupidoodle/peerbus/commit/ff5252f363010657ffdb71068c569ba541e04149))

- **plugin**: Antigravity plugin manifest next to the Claude Code one
  ([`da59bbb`](https://github.com/Stupidoodle/peerbus/commit/da59bbbaecc84497ce383454ffa5ce7c9a8978c7))

- **plugin**: Claude Code plugin with the asyncRewake wake hook
  ([`9439d2a`](https://github.com/Stupidoodle/peerbus/commit/9439d2ae80c510dc7c86344f79aa94ea8a7cae30))

- **setup**: One-command setup that asks before each change
  ([`8fccb23`](https://github.com/Stupidoodle/peerbus/commit/8fccb234eebf9756c69a27db7a0638c29e044d77))

- **store**: SQLite persistence for peers and messages
  ([`366a7f2`](https://github.com/Stupidoodle/peerbus/commit/366a7f23bf2f179f8c782e391a36e27e57faff9c))
