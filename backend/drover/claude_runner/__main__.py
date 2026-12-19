"""Production entry point for the runner sidecar."""

import sys

import uvicorn

from drover.claude_runner import RunnerOptions, create_app


def main() -> None:
    try:
        app = create_app(RunnerOptions.from_environment())
    except ValueError as error:
        # Names the settings only; the message never holds a value.
        sys.stderr.write(f"The Claude runner did not start. {error}\n")
        sys.exit(1)
    uvicorn.run(app, host="0.0.0.0", port=8080)  # noqa: S104


if __name__ == "__main__":
    main()
