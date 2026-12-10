#!/usr/bin/env python3
"""Rebuilds src/Drover.Connector/AgentRegistry.json from the ACP agent registry.

Usage: scripts/update-agent-registry.py <registry.json>
  (download https://cdn.agentclientprotocol.com/registry/v1/latest/registry.json first)

Keeps an agent only when the registry gives it a program of its own (a `binary` distribution) whose command name and
arguments are the same on every platform and which needs no environment variable. Agents the registry starts through
npx or uvx are left out: starting one would download and run a package. See docs/architecture/23-local-connector.md.
"""
import json
import posixpath
import sys


def command(entry):
    name = posixpath.basename(entry["cmd"].replace("\\", "/"))
    for ending in (".exe", ".cmd"):
        if name.lower().endswith(ending):
            name = name[: -len(ending)]
    return name, tuple(entry.get("args", []))


def main():
    registry = json.load(open(sys.argv[1], encoding="utf-8"))
    agents, seen = [], set()
    for agent in registry["agents"]:
        binary = agent["distribution"].get("binary")
        if not binary or any(entry.get("env") for entry in binary.values()):
            continue
        commands = {command(entry) for entry in binary.values()}
        if len(commands) != 1:
            continue
        name, arguments = commands.pop()
        if name in seen:
            continue
        seen.add(name)
        agents.append({"id": agent["id"], "name": agent["name"], "command": name, "arguments": list(arguments)})
    out = {"registryVersion": registry["version"], "agents": sorted(agents, key=lambda a: a["id"])}
    with open("src/Drover.Connector/AgentRegistry.json", "w", encoding="utf-8", newline="\n") as file:
        json.dump(out, file, indent=2)
        file.write("\n")


if __name__ == "__main__":
    main()
