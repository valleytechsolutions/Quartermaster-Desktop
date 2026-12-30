# Contributing

Start with the [development guide](docs/Development.md), then open an issue or a focused pull request against **main**.

## Report a problem

Include the Desktop version, operating system, Python/Qt versions for source installs, relevant adapter or GPS models, and the steps that trigger the problem. Describe what you expected and what happened. A small synthetic example is useful for report or import failures.

Remove API keys, passwords, precise home locations, private device addresses and account details before attaching logs or screenshots. Do not attach account or RTK credential files. For a native crash, describe whether it happened at startup, while scanning, when switching pages or during shutdown; provide a diagnostic dump privately if requested.

## Develop a change

1. Use a separate branch based on current main and retain existing contributor attribution and license notices.
2. Keep desktop workflows, Windows hardware backends and handheld compatibility intact. Put new handheld-specific behavior in Quartermaster Lite.
3. Add regression coverage for a fixed failure or changed behavior. Prefer bounded synthetic fixtures and local service doubles over live accounts or radios.
4. Run `python -m pyflakes qmdesk tests engine/quartermaster` and `python -m pytest -q tests`. The tests use an offscreen Qt application and isolated settings.
5. Update the relevant `docs/` pages. These pages are the source for the GitHub wiki. For interface changes, generate synthetic screenshots with `tools/screenshots.py` or silent tours with `tools/render-tour.py`.

Explain the problem, resulting behavior, validation and remaining limitations in the pull request. Report platform-specific skips and hardware checks separately. Passing a simulated-adapter test does not establish physical radio performance.

## Data and lifecycle boundaries

Keep widget creation and disposal on the Qt thread. Background readers should publish through the existing worker inboxes, with cancellation and bounded queues. Avoid reading entire histories or copying every tracked device on each refresh. Keep unlocated observations separate from positioned uploads, and preserve recoverable recordings when cleanup encounters damaged data.

Document engine provenance when porting upstream changes. A flat engine replacement can overwrite Desktop integration, and Cardputer-only GPIO features must stay gated to their target platform.
