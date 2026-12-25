# Roadmap

DroverHand lets you run a crew of bots on your own server. The aim is to give a person a useful first reply, a clear view of what each bot can do and a way to take over when the work needs judgment.

The [capability guide](docs/capabilities.md) links to open work by area. Follow the [tracking issue](https://github.com/Forrest-Technologies/droverhand/issues/377) and the [roadmap issues](https://github.com/Forrest-Technologies/droverhand/issues?q=is%3Aissue+label%3Aroadmap) for scope and status.

## Get a first reply

An owner starting with an empty server should be able to connect a model, create the lead bot and send it a useful job. Make it clear when a job needs a computer, what enabling it allows and how to continue without one.

- [Guide an owner through the first job](https://github.com/Forrest-Technologies/droverhand/issues/2039)
- [Test the browser app served by the deployment](https://github.com/Forrest-Technologies/droverhand/issues/618)

## Find the right place

Keep everyday work close to the conversation. A person should be able to find a bot or chat by name, inspect the bot's files and memory, and tell whether a setting affects them, the space or the whole server.

- [Group settings by who they affect](https://github.com/Forrest-Technologies/droverhand/issues/2025)
- [Reach the skills library from chat and Crew](https://github.com/Forrest-Technologies/droverhand/issues/2033)
- [Open a bot's work from a conversation](https://github.com/Forrest-Technologies/droverhand/issues/2037)
- [Jump to a bot, chat or setting](https://github.com/Forrest-Technologies/droverhand/issues/604)

## Stay in control of longer jobs

A person should be able to leave a chat, reconnect and see what ran, which bot did it and where a decision is needed. Make interrupted work recoverable and keep limits in force when one bot hands work to another.

- [Recover an interrupted reply stream](https://github.com/Forrest-Technologies/droverhand/issues/556)
- [Carry limits across turns and handoffs](https://github.com/Forrest-Technologies/droverhand/issues/343)
- [Recover files before a bot computer is retired](https://github.com/Forrest-Technologies/droverhand/issues/415)

## Run the service over time

Make upgrades and restores routine for an operator. Keep the shared React and React Native screens usable across devices while the Python server owns execution, access checks and saved history.

- [Test backup and restore together](https://github.com/Forrest-Technologies/droverhand/issues/474)
- [Check that desktop packages install and launch](https://github.com/Forrest-Technologies/droverhand/issues/611)

## Contributing

Start with the [architecture guide](docs/architecture/README.md) and [decision records](docs/adr/README.md). Follow the [contribution rules](AGENTS.md) for one issue, one branch and one pull request against `develop`. The [earlier milestone plan](docs/roadmap.md) preserves the original issue groupings.
