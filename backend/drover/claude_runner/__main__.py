"""Production entry point for the runner sidecar."""

import uvicorn

from drover.claude_runner import RunnerOptions, create_app


def main() -> None:
    uvicorn.run(create_app(RunnerOptions.from_environment()), host="0.0.0.0", port=8080)  # noqa: S104


if __name__ == "__main__":
    main()
