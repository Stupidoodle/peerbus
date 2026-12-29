# CHANGELOG

<!-- version list -->

## v0.6.1 (2026-12-29)

### Bug Fixes

- **claude**: Only what the user typed goes to the peers they name
  ([`86365e7`](https://github.com/Stupidoodle/peerbus/commit/86365e70cc5e9f4a5b3ba453a0a348569bb83559))

### Testing

- Use made-up session names
  ([`3d01216`](https://github.com/Stupidoodle/peerbus/commit/3d012165eaf78a384008e73aebb88ebc81edae6f))


## v0.6.0 (2026-12-23)

### Bug Fixes

- **agy**: After /clear, mail goes to the conversation on screen
  ([`8889552`](https://github.com/Stupidoodle/peerbus/commit/8889552bc1e81cd900b8831c8726ecb531d80aab))

- **daemon**: Mail stays with the session it was written to, and a name nobody has is refused
  ([`e23b371`](https://github.com/Stupidoodle/peerbus/commit/e23b371f5cf5bc2cc32c7604f81402459598867e))

- **daemon**: Of several listeners on one name, only the newest gets a message
  ([`3256bb8`](https://github.com/Stupidoodle/peerbus/commit/3256bb84be48b5b9e1c0e578fa949fcb531f4a74))

### Continuous Integration

- **release**: Enable uv cache and move lightweight jobs to ubuntu-slim
  ([`cfb1cce`](https://github.com/Stupidoodle/peerbus/commit/cfb1cce419d6f3c7e2b0c4185a71efbbd7d40654))

### Documentation

- How sessions are named and who gets a message
  ([`06d8fe3`](https://github.com/Stupidoodle/peerbus/commit/06d8fe30d2f3d1af222a541b5ceb2d161b1972f8))

### Features

- Sessions go by their own name and follow it, and helpers sit under them
  ([`bb1e808`](https://github.com/Stupidoodle/peerbus/commit/bb1e808522e744e2e3ac7ae8cfbc1fba028eed55))

### Testing

- Share the scratch bus and stop daemons that listeners start
  ([`bd3166b`](https://github.com/Stupidoodle/peerbus/commit/bd3166b6cb42eaf48c80991cff788dfa2beb5e4e))


## v0.5.3 (2026-12-20)

### Bug Fixes

- **access**: An observer sees only its allow list, and no grant owns every name
  ([`fe5d012`](https://github.com/Stupidoodle/peerbus/commit/fe5d012196f6472395fd5f3c0fbc8e30319c9a36))

- **access**: The first grant writes the bus token even with PEERBUS_TOKEN set in the shell
  ([`5e0102f`](https://github.com/Stupidoodle/peerbus/commit/5e0102f4086a8c6093f8570ecc46969152ee65cd))

- **access**: Update --allow '' empties the lists instead of keeping the old ones
  ([`8e09cdc`](https://github.com/Stupidoodle/peerbus/commit/8e09cdccf2459b8590d5e60c1e6d225e663db27e))

- **cli**: Peerbus restart only ever stops a peerbus daemon
  ([`83ce8d2`](https://github.com/Stupidoodle/peerbus/commit/83ce8d2b4e5e30971b010667d97cab175e8bc63f))

- **cli**: Token and access grant refuse to print a secret the running daemon would ignore
  ([`435a23b`](https://github.com/Stupidoodle/peerbus/commit/435a23bd574755a8223dd8aa9eb5aaf6561d38a5))

- **daemon**: A grant reads nothing from before it was made
  ([`fbca148`](https://github.com/Stupidoodle/peerbus/commit/fbca1483b2e6e1b7a0a6cad58339e8d84919b82f))

- **daemon**: A grant's session that never joined still leaves when the grant is revoked
  ([`78d33c0`](https://github.com/Stupidoodle/peerbus/commit/78d33c0953d940ec873f57f99f4e8b09eff2f518))

- **daemon**: Cc is trimmed for every grant that claims the reader
  ([`51be670`](https://github.com/Stupidoodle/peerbus/commit/51be670597a3827df4c19de0d90e894e2f88179c))

- **daemon**: Changing a grant ends the streams opened under its old rules
  ([`5cd631e`](https://github.com/Stupidoodle/peerbus/commit/5cd631e98fa5421a64cb6991b2034d0227ecdb4d))

- **daemon**: History limit is checked and kept to 1-500
  ([`66111e4`](https://github.com/Stupidoodle/peerbus/commit/66111e4aaec08f5b0a318b2fdb56cde8aaed8d26))

- **hooks**: The prompt hook on a scoped machine sends as the grant's name
  ([`d3dbec5`](https://github.com/Stupidoodle/peerbus/commit/d3dbec53082e03c01777d6b454c8201faad2a8e6))

### Code Style

- One blank line between the access tests
  ([`94652f0`](https://github.com/Stupidoodle/peerbus/commit/94652f02765eb40ccec10ff3cde94f901c48627f))


## v0.5.2 (2026-12-20)

### Bug Fixes

- **cli**: On a machine with a scoped token, send and listen default to its name
  ([`744a168`](https://github.com/Stupidoodle/peerbus/commit/744a168458713caf21de2340734d6d0fd8ee08da))

- **daemon**: Sessions sharing a prefix grant get their own names
  ([`d239f93`](https://github.com/Stupidoodle/peerbus/commit/d239f93b80671c7c11ac596200a3f9bffd78871d))

### Testing

- A listener reconnects by itself after the bus token rotates
  ([`a875c46`](https://github.com/Stupidoodle/peerbus/commit/a875c462134cdb5299a69dc4d1522461902526a7))


## v0.5.1 (2026-12-20)

### Bug Fixes

- **daemon**: A grant takes its reserved name over from the session that held it
  ([`cf8e9df`](https://github.com/Stupidoodle/peerbus/commit/cf8e9df96f2d529bb11b6e0a98d0dff18e3de022))

### Documentation

- Lint the tests too
  ([`3300c24`](https://github.com/Stupidoodle/peerbus/commit/3300c243289660ee9af0f58ff6c8a61c520e2f56))


## v0.5.0 (2026-12-20)

### Bug Fixes

- **config**: A hub chosen with connect is remote, even through a tunnel on this machine's port
  ([`abfe78e`](https://github.com/Stupidoodle/peerbus/commit/abfe78eb65c70ea07c31eb4b8f3ab6363eb6dcae))

### Documentation

- @ in agy is sent by the agent, codex queue needs --message, setup steps ask through Setup.step
  ([`722dd94`](https://github.com/Stupidoodle/peerbus/commit/722dd9458f27fec7d095001843105c3bae6519a8))

- Scoped access, peerbus restart, the test suite and the new endpoints
  ([`5b11603`](https://github.com/Stupidoodle/peerbus/commit/5b116037d0b2091a239c9cf284823f5bbce30ac3))

### Features

- **cli**: Peerbus access grant, list, update, rotate and revoke
  ([`6c27698`](https://github.com/Stupidoodle/peerbus/commit/6c27698ef93107f832c3c24b7a4788afa1c4a773))

- **cli**: Peerbus restart, and a note when the daemon is older than the CLI
  ([`a46dd23`](https://github.com/Stupidoodle/peerbus/commit/a46dd236590919a421a36b976aba2fc0ddc428e2))

- **daemon**: Scoped tokens, enforced on every endpoint
  ([`4224221`](https://github.com/Stupidoodle/peerbus/commit/42242212394144e3f06e200aa9b4ecbee603f7a4))

- **store**: Grants table; a token is kept only as its sha256
  ([`390ff87`](https://github.com/Stupidoodle/peerbus/commit/390ff87603b52aeaffc21ad220ce0afbe0d52a0b))

### Testing

- Scoped access and restarts against a real daemon
  ([`ed2669a`](https://github.com/Stupidoodle/peerbus/commit/ed2669acc12e19d777a95d2127d5234af345e5a5))


## v0.4.0 (2026-12-20)

### Code Style

- Sorted imports, explicit subprocess checks, deliberate broad catches marked
  ([`980b240`](https://github.com/Stupidoodle/peerbus/commit/980b240aa0acc7c4cd1455c330ec2979db69d04d))

### Continuous Integration

- Publish to the official MCP registry after PyPI
  ([`df303a9`](https://github.com/Stupidoodle/peerbus/commit/df303a99ebd7c8bceb67d9e0bc1e40c53e9113b4))

- **registry**: Name the server with the GitHub owner's exact case
  ([`34eb550`](https://github.com/Stupidoodle/peerbus/commit/34eb550f694136a3554cadf9d07a4b4dde754d45))

### Documentation

- Contributing guide with how to add a harness, AGENTS.md for coding agents
  ([`e9fbd85`](https://github.com/Stupidoodle/peerbus/commit/e9fbd8576a736a12c72fe91cde741ae69ee3ca90))

- **assets**: GitHub social preview card
  ([`f2680c2`](https://github.com/Stupidoodle/peerbus/commit/f2680c23b071a721c558d7fbdcbc873763131155))

- **readme**: Demo GIF, @ tags, contributing pointer
  ([`969817c`](https://github.com/Stupidoodle/peerbus/commit/969817c12376b5f4a7fe70b904382e405429741f))

- **readme**: Strix sends findings, it has no idle state to wake from
  ([`cd34f9d`](https://github.com/Stupidoodle/peerbus/commit/cd34f9d3ebe512e9e6884840d091ac1c64aa2e09))

### Features

- **daemon**: A message also reaches every live peer it @-mentions
  ([`fb8a844`](https://github.com/Stupidoodle/peerbus/commit/fb8a844a8afa48937af4a479a251b076b6409b4a))

- **hooks**: Typing @peer in a prompt sends it there at once
  ([`1dd6f5b`](https://github.com/Stupidoodle/peerbus/commit/1dd6f5b1fc47c23db1f01b203a9a0436029bbed7))

- **mcp**: Instructions written for the harness that runs the server
  ([`b1e57ad`](https://github.com/Stupidoodle/peerbus/commit/b1e57adbf1c92688173a3c41e24422c238ce4541))


## v0.3.0 (2026-12-20)

### Documentation

- **readme**: Setup offers the tool permission
  ([`7c6ef95`](https://github.com/Stupidoodle/peerbus/commit/7c6ef959571cf672ced903d1c230cfcac550a012))

### Features

- **plugin**: Cablecar icon for Claude Code and agy
  ([`6d0c978`](https://github.com/Stupidoodle/peerbus/commit/6d0c9788585b6bea4daa2221fa6d8a4a82aac958))

- **setup**: Offer to let the peerbus tools run without a permission question
  ([`7754092`](https://github.com/Stupidoodle/peerbus/commit/77540921c7ffa71c4a8d2bcb286cb75b7eb6c7aa))


## v0.2.0 (2026-12-20)

### Bug Fixes

- **cli**: Connect refuses while PEERBUS_URL or PEERBUS_TOKEN would override it
  ([`a4be0e3`](https://github.com/Stupidoodle/peerbus/commit/a4be0e3c9765559838197266a19460f7b8ef9b53))

- **cli**: Peers works against a 0.1 daemon that reports no host
  ([`437e572`](https://github.com/Stupidoodle/peerbus/commit/437e572bafc7ede376f450a26a3182d43a37a734))

- **client**: A timeout means the bus is unreachable, and streams wait it out
  ([`37beaf9`](https://github.com/Stupidoodle/peerbus/commit/37beaf922673e5e4a32caefaaae17ac045e9cd5e))

- **config**: Fix the machine name at first use
  ([`a8a3030`](https://github.com/Stupidoodle/peerbus/commit/a8a30308ef7ee795952c2023e4541799e1491de8))

- **config**: Send this machine's token only to its own bus, and treat tunnels as remote
  ([`765737b`](https://github.com/Stupidoodle/peerbus/commit/765737b24dedb732b8446106955f3560bc6da2f6))

- **daemon**: A live session's name and mail stay its own
  ([`8e04b95`](https://github.com/Stupidoodle/peerbus/commit/8e04b95e9cc5f324b5ab60acd93c6ce9c1c6e929))

- **daemon**: Count a remote peer's last contact from its last stream, ack or send
  ([`edb9f44`](https://github.com/Stupidoodle/peerbus/commit/edb9f442e2aa98dd89838605792ff07b4e013e2e))

- **daemon**: Sessions on a WireGuard or LAN hub find its daemon
  ([`d010666`](https://github.com/Stupidoodle/peerbus/commit/d0106661ee4dece99e0d552b2db4e962d913ff39))

- **mcp**: Back off when the channel stream fails instead of spinning
  ([`8c066bd`](https://github.com/Stupidoodle/peerbus/commit/8c066bd9cd8f59b0368c2dda27f865e87c16f614))

### Continuous Integration

- Publish an existing tag to PyPI and npm on manual dispatch
  ([`1c76721`](https://github.com/Stupidoodle/peerbus/commit/1c7672168bb7b073f14a62a88d22a36f0e72a864))

- **release**: List every change in first-release notes, bot as release author
  ([`4ad2c70`](https://github.com/Stupidoodle/peerbus/commit/4ad2c700a0152c75206e533c4ef7c09cfc92e800))

### Documentation

- **changelog**: Regenerate v0.1.0 with the full change list
  ([`9c2da98`](https://github.com/Stupidoodle/peerbus/commit/9c2da9887f6310c173de86a0ad1bb158efa4bea1))

- **readme**: Keep the hub's daemon running
  ([`9f69eff`](https://github.com/Stupidoodle/peerbus/commit/9f69efff12f9ae7c53e91437913adfcc884bb72f))

- **readme**: Sharing one bus across machines
  ([`4898f94`](https://github.com/Stupidoodle/peerbus/commit/4898f94c2b87104650d9d48d916234f0a0c5d7e2))

- **readme**: Tested on Debian 13 and across machines
  ([`e7af45d`](https://github.com/Stupidoodle/peerbus/commit/e7af45d8060508533566b2dc26d7c2adac9d0379))

### Features

- **cli**: Token and connect commands, host column in peers
  ([`3843041`](https://github.com/Stupidoodle/peerbus/commit/384304169e4ac40bc1e67babfd4fef54dfcf04f1))

- **client**: Use a bus on another machine
  ([`66a76fb`](https://github.com/Stupidoodle/peerbus/commit/66a76fbf0acbdbaaaf536e7725f62443753814d9))

- **daemon**: Token auth and per-machine name ownership
  ([`104c0d1`](https://github.com/Stupidoodle/peerbus/commit/104c0d1ebe8d10c9c1f125d58cd7b09d795a6739))

- **store**: Remember which machine each peer is on
  ([`e1d2ccd`](https://github.com/Stupidoodle/peerbus/commit/e1d2ccdfad37a22b5318491f994039b9ea3b66e4))

### Refactoring

- **identity**: Share the name-suffix rule with the daemon
  ([`40dd7d9`](https://github.com/Stupidoodle/peerbus/commit/40dd7d95be7b91dfb0e5bdfee50b1795df0078f1))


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
